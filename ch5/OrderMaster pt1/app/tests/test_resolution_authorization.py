"""User Story 3: the tool-boundary checks re-derive their own conclusions
independently — they do not trust the agent's internal reasoning or an
already-passed schema guardrail (FR-010).

Two separate checks: `authorize_refund` (does the requesting tenant own
this order? — an actual authorization decision) and
`validate_refund_amount` (is the amount within the order's total? — a
business-invariant bounds check, not authorization, re-verified here as
defense in depth)."""

from datetime import datetime, timezone

import pytest

import app.resolution.service as service
import app.store as store
from app.models import Order, OrderItem, OrderStatus
from app.refund_policy import Rejection
from app.resolution.authorization import AuthorizationError, authorize_refund, validate_refund_amount


@pytest.fixture(autouse=True)
def clear_stores():
    store.orders.clear()
    yield
    store.orders.clear()


def make_order(tenant_id="acme", price=50.0):
    now = datetime.now(timezone.utc)
    return Order(
        id="order-1",
        customer_name="Ada",
        items=[OrderItem(product="widget", quantity=1, unit_price=price)],
        status=OrderStatus.SHIPPED,
        created_at=now,
        updated_at=now,
        tenant_id=tenant_id,
    )


def test_authorization_rejects_a_tenant_mismatch_even_if_the_caller_believes_it_is_authorized():
    """Simulates a caller whose own reasoning concluded 'authorized' — the
    order genuinely belongs to a different tenant than the one requesting,
    and the tool-boundary check must catch it regardless of that belief."""
    order = make_order(tenant_id="acme")

    with pytest.raises(AuthorizationError) as exc_info:
        authorize_refund(order, tenant_id="globex")
    assert "tenant_mismatch" == exc_info.value.reason


def test_authorization_allows_a_correctly_scoped_tenant():
    order = make_order(tenant_id="acme")
    authorize_refund(order, tenant_id="acme")  # does not raise


def test_amount_validation_rejects_an_amount_exceeding_total_even_if_a_schema_guardrail_already_passed_it():
    order = make_order(tenant_id="acme", price=50.0)

    with pytest.raises(Rejection) as exc_info:
        validate_refund_amount(order, order.total + 1)
    assert "amount_exceeds_total" == exc_info.value.predicate


def test_amount_validation_allows_an_amount_within_total():
    order = make_order(tenant_id="acme", price=50.0)
    validate_refund_amount(order, order.total)  # does not raise


def test_resolve_escalates_via_the_authorization_trigger_when_the_tenant_check_rejects(monkeypatch):
    """Wiring proof for FR-010: even though a normal request can't reach a
    failing authorize_refund() (the tenant is already confirmed earlier in
    the pipeline), process_refund_request() must still escalate correctly through this
    exact path if the independent check ever does reject."""
    order = make_order(tenant_id="acme", price=50.0)
    store.orders[order.id] = order

    def always_rejects(order, tenant_id):
        raise AuthorizationError("tenant_mismatch")

    monkeypatch.setattr(service, "authorize_refund", always_rejects)

    result = service.process_refund_request(order.id, "acme", "this arrived damaged, please refund")

    assert "held" == result.kind
    assert "authorization" == result.trigger
    assert store.orders[order.id].refund is None


def test_resolve_escalates_via_the_authorization_trigger_when_the_amount_check_rejects(monkeypatch):
    """Same wiring proof for the amount-validation half of the tool-boundary
    check."""
    order = make_order(tenant_id="acme", price=50.0)
    store.orders[order.id] = order

    def always_rejects(order, amount):
        raise Rejection("amount_exceeds_total")

    monkeypatch.setattr(service, "validate_refund_amount", always_rejects)

    result = service.process_refund_request(order.id, "acme", "this arrived damaged, please refund")

    assert "held" == result.kind
    assert "authorization" == result.trigger
    assert store.orders[order.id].refund is None
