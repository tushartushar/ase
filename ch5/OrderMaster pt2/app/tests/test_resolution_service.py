"""US3/AC5: a low-confidence retrieval (a tenant with a policy corpus, but
no chunk matching this request's query) routes to hold-and-review instead
of proceeding to decide/act."""

from datetime import datetime, timezone

import pytest

import app.resolution.store as resolution_store
import app.store as store
from app.models import Order, OrderItem, OrderStatus
from app.resolution.extraction import stub_extractor
from app.resolution.models import StructuredClaim
from app.resolution.retrieval import ingest_policy_chunk
from app.resolution.service import process_refund_request


@pytest.fixture(autouse=True)
def clear_stores():
    store.orders.clear()
    resolution_store.policy_chunks.clear()
    resolution_store.hold_and_review.clear()
    yield
    store.orders.clear()
    resolution_store.policy_chunks.clear()
    resolution_store.hold_and_review.clear()


def make_order(order_id="order-1", tenant_id="acme"):
    now = datetime.now(timezone.utc)
    order = Order(
        id=order_id,
        customer_name="Ada",
        items=[OrderItem(product="widget", quantity=1, unit_price=50.0)],
        status=OrderStatus.SHIPPED,
        created_at=now,
        updated_at=now,
        tenant_id=tenant_id,
    )
    store.orders[order.id] = order
    return order


def test_resolve_escalates_when_the_tenant_has_a_corpus_but_nothing_matches():
    order = make_order()
    ingest_policy_chunk("acme", "totally unrelated shipping timeline information", "v1")

    result = process_refund_request(
        order.id,
        "acme",
        "please refund this",
        extractor=stub_extractor(
            StructuredClaim(item="widget", reason="zzznomatchzzz", requested_remedy="refund")
        ),
    )

    assert "held" == result.kind
    assert "low_confidence_retrieval" == result.trigger
    assert store.orders[order.id].refund is None


def test_resolve_proceeds_normally_when_the_tenant_has_no_policy_corpus_at_all():
    """A brand-new tenant with nothing ingested yet has nothing to be
    low-confidence about — this must not block the MVP happy path."""
    order = make_order()

    result = process_refund_request(order.id, "acme", "this arrived damaged, please refund")

    assert "refunded" == result.kind
    assert store.orders[order.id].refund is not None


def test_resolve_proceeds_when_the_tenants_corpus_has_a_matching_chunk():
    order = make_order()
    ingest_policy_chunk("acme", "damaged items are refunded in full", "v1")

    result = process_refund_request(
        order.id,
        "acme",
        "this arrived damaged, please refund",
        extractor=stub_extractor(
            StructuredClaim(item="widget", reason="item damaged", requested_remedy="refund")
        ),
    )

    assert "refunded" == result.kind
