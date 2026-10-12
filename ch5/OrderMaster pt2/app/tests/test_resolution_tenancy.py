"""User Story 1: policy/history retrieval is structurally tenant-scoped,
not filtered post-hoc (FR-004)."""

from datetime import datetime, timezone

import pytest

import app.store as store
import app.resolution.store as resolution_store
from app.models import Order, OrderItem, OrderStatus
from app.resolution.retrieval import ingest_policy_chunk, retrieve_policy
from app.resolution.tenancy import (
    OrderNotVisible,
    extract_tenant_header,
    get_order_for_tenant,
    list_customer_history,
)


@pytest.fixture(autouse=True)
def clear_stores():
    store.orders.clear()
    resolution_store.policy_chunks.clear()
    resolution_store.hold_and_review.clear()
    yield
    store.orders.clear()
    resolution_store.policy_chunks.clear()
    resolution_store.hold_and_review.clear()


def make_order(order_id, tenant_id, customer_name="Ada"):
    now = datetime.now(timezone.utc)
    order = Order(
        id=order_id,
        customer_name=customer_name,
        items=[OrderItem(product="widget", quantity=1, unit_price=10.0)],
        status=OrderStatus.SHIPPED,
        created_at=now,
        updated_at=now,
        tenant_id=tenant_id,
    )
    store.orders[order.id] = order
    return order


def test_policy_retrieval_for_tenant_a_excludes_tenant_bs_documents():
    ingest_policy_chunk("acme", "Acme refunds damaged items within 30 days", "v1")
    ingest_policy_chunk("globex", "Globex refunds damaged items within 14 days", "v1")

    results = retrieve_policy("acme", "damaged items refund")

    assert len(results) == 1
    assert "Acme" in results[0].text
    assert all("Globex" not in chunk.text for chunk in results)


def test_history_retrieval_excludes_other_tenants_orders_for_the_same_customer_name():
    make_order("order-a", "acme", customer_name="Ada")
    other_tenant_same_name = make_order("order-b", "globex", customer_name="Ada")
    target = make_order("order-c", "acme", customer_name="Ada")

    history = list_customer_history("acme", target)

    assert other_tenant_same_name not in history
    assert {o.id for o in history} == {"order-a"}


def test_get_order_for_tenant_raises_on_wrong_tenant_identically_to_missing():
    make_order("order-x", "acme")

    with pytest.raises(OrderNotVisible):
        get_order_for_tenant("order-x", "globex")

    with pytest.raises(OrderNotVisible):
        get_order_for_tenant("does-not-exist", "acme")


def test_extract_tenant_header_rejects_blank():
    with pytest.raises(ValueError):
        extract_tenant_header("   ")
    with pytest.raises(ValueError):
        extract_tenant_header(None)
    assert extract_tenant_header(" acme ") == "acme"
