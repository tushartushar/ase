"""Shared fixtures for the refund-requests tests (spec 005)."""

from datetime import datetime, timezone

import app.resolution.store as resolution_store
import app.store as store
from app.models import Order, OrderItem, OrderStatus

TENANT = "acme"


def reset_stores():
    store.orders.clear()
    resolution_store.policy_chunks.clear()
    resolution_store.hold_and_review.clear()


def make_order(order_id="order-1", tenant_id=TENANT, status=OrderStatus.SHIPPED, price=50.0, customer="Ada"):
    now = datetime.now(timezone.utc)
    order = Order(
        id=order_id,
        customer_name=customer,
        items=[OrderItem(product="widget", quantity=1, unit_price=price)],
        status=status,
        created_at=now,
        updated_at=now,
        tenant_id=tenant_id,
    )
    store.orders[order.id] = order
    return order


def refund_request(client, order_id, tenant=TENANT, key=None, body=None):
    headers = {"X-Tenant-Id": tenant}
    if key is not None:
        headers["Idempotency-Key"] = key
    if body is None:
        return client.post(f"/orders/{order_id}/refund-requests", headers=headers)
    return client.post(f"/orders/{order_id}/refund-requests", headers=headers, json=body)


def assert_held(result, trigger, order_id, status=OrderStatus.SHIPPED):
    """A held outcome means no money moved and the order did not change (SC-008)."""
    if hasattr(result, "status_code"):
        assert 202 == result.status_code, result.text
        body = result.json()
        assert "held" == body["status"]
        assert trigger == body["trigger"]
        assert body["review_id"]
    else:
        assert "held" == result.kind
        assert trigger == result.trigger
        assert result.review_id
    order = store.orders[order_id]
    assert status == order.status
    assert order.refund is None
