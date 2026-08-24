import uuid

import pytest
from fastapi.testclient import TestClient

import app.store as store
from app.main import app

client = TestClient(app)

ITEM = {"product": "Widget", "quantity": 2, "unit_price": 9.99}


@pytest.fixture(autouse=True)
def clear_store():
    store.orders.clear()
    yield
    store.orders.clear()


def create_order(**kwargs):
    payload = {"customer_name": "Alice", "items": [ITEM], **kwargs}
    return client.post("/orders", json=payload)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# POST /orders
# ---------------------------------------------------------------------------

def test_create_order_happy_path():
    r = create_order()
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "PENDING"
    assert data["customer_name"] == "Alice"
    assert len(data["items"]) == 1
    assert "id" in data


def test_create_order_empty_items_rejected():
    r = client.post("/orders", json={"customer_name": "Alice", "items": []})
    assert r.status_code == 422


def test_create_order_invalid_quantity_rejected():
    r = client.post("/orders", json={"customer_name": "Alice", "items": [
        {"product": "X", "quantity": 0, "unit_price": 1.0}
    ]})
    assert r.status_code == 422


def test_create_order_multiple_items():
    items = [
        {"product": "Widget", "quantity": 2, "unit_price": 9.99},
        {"product": "Gadget", "quantity": 1, "unit_price": 24.50},
        {"product": "Doohickey", "quantity": 5, "unit_price": 3.00},
    ]
    r = client.post("/orders", json={"customer_name": "Alice", "items": items})
    assert r.status_code == 201
    data = r.json()
    assert len(data["items"]) == 3
    assert data["items"][0]["product"] == "Widget"
    assert data["items"][1]["product"] == "Gadget"
    assert data["items"][2]["product"] == "Doohickey"


def test_create_order_negative_price_rejected():
    r = client.post("/orders", json={"customer_name": "Alice", "items": [
        {"product": "X", "quantity": 1, "unit_price": -1.0}
    ]})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# GET /orders
# ---------------------------------------------------------------------------

def test_list_orders_empty():
    r = client.get("/orders")
    assert r.status_code == 200
    assert r.json() == []


def test_list_orders_returns_all():
    create_order()
    create_order(customer_name="Bob")
    r = client.get("/orders")
    assert r.status_code == 200
    assert len(r.json()) == 2


def test_list_orders_filter_by_status():
    order_id = create_order().json()["id"]
    create_order(customer_name="Bob")  # stays PENDING

    client.patch(f"/orders/{order_id}/status", json={"status": "CONFIRMED"})

    pending = client.get("/orders", params={"status": "PENDING"}).json()
    confirmed = client.get("/orders", params={"status": "CONFIRMED"}).json()

    assert len(pending) == 1
    assert len(confirmed) == 1
    assert confirmed[0]["id"] == order_id


# ---------------------------------------------------------------------------
# GET /orders/{id}
# ---------------------------------------------------------------------------

def test_get_order_happy_path():
    order_id = create_order().json()["id"]
    r = client.get(f"/orders/{order_id}")
    assert r.status_code == 200
    assert r.json()["id"] == order_id


def test_get_order_not_found():
    r = client.get("/orders/does-not-exist")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# PATCH /orders/{id}/status — valid transitions
# ---------------------------------------------------------------------------

def _advance(order_id, *statuses):
    for s in statuses:
        r = client.patch(f"/orders/{order_id}/status", json={"status": s})
        assert r.status_code == 200, r.text
    return r.json()


def test_transition_pending_to_confirmed():
    oid = create_order().json()["id"]
    data = _advance(oid, "CONFIRMED")
    assert data["status"] == "CONFIRMED"


def test_transition_pending_to_cancelled():
    oid = create_order().json()["id"]
    data = _advance(oid, "CANCELLED")
    assert data["status"] == "CANCELLED"
    assert data["refund"] is None


def test_transition_confirmed_to_shipped():
    oid = create_order().json()["id"]
    data = _advance(oid, "CONFIRMED", "SHIPPED")
    assert data["status"] == "SHIPPED"


def test_transition_confirmed_to_cancelled_with_refund():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "CANCELLED"
    assert data["refund"]["amount"] == 2 * 9.99
    assert data["refund"]["refunded_at"] is not None


def test_transition_shipped_to_delivered():
    oid = create_order().json()["id"]
    data = _advance(oid, "CONFIRMED", "SHIPPED", "DELIVERED")
    assert data["status"] == "DELIVERED"


def test_transition_shipped_to_cancelled_with_refund():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "CANCELLED"
    assert data["refund"]["amount"] == 2 * 9.99
    assert data["refund"]["refunded_at"] is not None


# ---------------------------------------------------------------------------
# PATCH /orders/{id}/status — refund eligibility (cancel-with-refund)
# ---------------------------------------------------------------------------

def test_refund_rejected_on_pending_order():
    oid = create_order().json()["id"]
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert r.status_code == 422
    data = client.get(f"/orders/{oid}").json()
    assert data["status"] == "PENDING"
    assert data["refund"] is None


def test_plain_cancel_rejected_on_confirmed_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED"})
    assert r.status_code == 422


def test_plain_cancel_rejected_on_shipped_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED"})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# PATCH /orders/{id}/status — invalid transitions (422)
# ---------------------------------------------------------------------------

def test_invalid_transition_pending_to_shipped():
    oid = create_order().json()["id"]
    r = client.patch(f"/orders/{oid}/status", json={"status": "SHIPPED"})
    assert r.status_code == 422


def test_invalid_transition_pending_to_delivered():
    oid = create_order().json()["id"]
    r = client.patch(f"/orders/{oid}/status", json={"status": "DELIVERED"})
    assert r.status_code == 422


def test_invalid_transition_confirmed_to_delivered():
    oid = create_order().json()["id"]
    client.patch(f"/orders/{oid}/status", json={"status": "CONFIRMED"})
    r = client.patch(f"/orders/{oid}/status", json={"status": "DELIVERED"})
    assert r.status_code == 422


def test_invalid_transition_from_terminal_delivered():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED", "DELIVERED")
    for target in ("CONFIRMED", "SHIPPED", "CANCELLED", "PENDING"):
        r = client.patch(f"/orders/{oid}/status", json={"status": target})
        assert r.status_code == 422
        assert "none — terminal state" in r.json()["detail"]


def test_invalid_transition_from_terminal_cancelled():
    oid = create_order().json()["id"]
    _advance(oid, "CANCELLED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "PENDING"})
    assert r.status_code == 422
    assert "none — terminal state" in r.json()["detail"]


def test_update_status_order_not_found():
    r = client.patch("/orders/no-such-id/status", json={"status": "CONFIRMED"})
    assert r.status_code == 404


def test_refund_rejected_on_delivered_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED", "DELIVERED")
    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert r.status_code == 422


def test_refund_rejected_on_already_cancelled_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    first = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert first.status_code == 200
    original_refund = first.json()["refund"]

    second = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": True})
    assert second.status_code == 422

    data = client.get(f"/orders/{oid}").json()
    assert data["refund"] == original_refund


def test_refund_rejected_on_missing_order():
    r = client.patch("/orders/no-such-id/status", json={"status": "CANCELLED", "refunded": True})
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /orders/{id}
# ---------------------------------------------------------------------------

def test_delete_order_happy_path():
    oid = create_order().json()["id"]
    r = client.delete(f"/orders/{oid}")
    assert r.status_code == 204
    assert client.get(f"/orders/{oid}").status_code == 404


def test_delete_order_not_found():
    r = client.delete("/orders/no-such-id")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# POST /orders/bulk-cancel
# ---------------------------------------------------------------------------

def test_bulk_cancel_cancels_pending_order():
    oid = create_order().json()["id"]
    r = client.post("/orders/bulk-cancel", json={"order_ids": [oid]})
    assert r.status_code == 200
    data = r.json()
    assert data["cancelled"] == [oid]
    assert data["skipped"] == []


def test_bulk_cancel_skips_missing_order():
    r = client.post("/orders/bulk-cancel", json={"order_ids": ["no-such-id"]})
    assert r.status_code == 200
    data = r.json()
    assert data["cancelled"] == []
    assert data["skipped"] == ["no-such-id"]


def test_bulk_cancel_skips_confirmed_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    r = client.post("/orders/bulk-cancel", json={"order_ids": [oid]})
    assert r.status_code == 200
    data = r.json()
    assert data["cancelled"] == []
    assert data["skipped"] == [oid]
    assert client.get(f"/orders/{oid}").json()["status"] == "CONFIRMED"


# ---------------------------------------------------------------------------
# POST /orders/{id}/refund
#
# Per constitution Principle VII, these hand-written tests cover internal
# business logic only (idempotent replay, refund amount correctness) — they
# are not this endpoint's contract-conformance proof. That proof is
# app/tests/test_refund_contract.py, which fuzzes the endpoint against
# api/refund.openapi.yaml via Schemathesis.
# ---------------------------------------------------------------------------

def _refund(order_id, key=None):
    key = key or str(uuid.uuid4())
    return client.post(f"/orders/{order_id}/refund", headers={"Idempotency-Key": key})


def test_refund_endpoint_issues_refund_on_confirmed_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    r = _refund(oid)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["amount"] == 2 * 9.99
    assert data["status"] == "succeeded"
    assert "refund_id" in data


def test_refund_endpoint_issues_refund_on_shipped_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED")
    r = _refund(oid)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["amount"] == 2 * 9.99
    assert data["status"] == "succeeded"


def test_refund_endpoint_replay_same_key_returns_original_result():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    key = str(uuid.uuid4())
    first = _refund(oid, key)
    assert first.status_code == 200
    second = _refund(oid, key)
    assert second.status_code == 200
    assert second.json() == first.json()


def test_refund_endpoint_rejected_on_pending_order():
    oid = create_order().json()["id"]
    r = _refund(oid)
    assert r.status_code == 422
    data = client.get(f"/orders/{oid}").json()
    assert data["status"] == "PENDING"
    assert data["refund"] is None


def test_refund_endpoint_rejected_on_delivered_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED", "SHIPPED", "DELIVERED")
    r = _refund(oid)
    assert r.status_code == 422


def test_refund_endpoint_rejected_with_mismatched_key_on_refunded_order():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    first = _refund(oid)
    assert first.status_code == 200
    original = client.get(f"/orders/{oid}").json()["refund"]

    second = _refund(oid)  # fresh, different key
    assert second.status_code == 422

    data = client.get(f"/orders/{oid}").json()
    assert data["refund"] == original


def test_refund_endpoint_rejected_on_missing_order():
    r = _refund("no-such-id")
    assert r.status_code == 404


def test_refund_endpoint_rejected_when_header_missing():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    r = client.post(f"/orders/{oid}/refund")
    assert r.status_code == 422
