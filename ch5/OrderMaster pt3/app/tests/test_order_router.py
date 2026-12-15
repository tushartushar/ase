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


def test_transition_shipped_to_delivered():
    oid = create_order().json()["id"]
    data = _advance(oid, "CONFIRMED", "SHIPPED", "DELIVERED")
    assert data["status"] == "DELIVERED"


# ---------------------------------------------------------------------------
# PATCH /orders/{id}/status — no longer issues refunds (spec 005, US2)
# ---------------------------------------------------------------------------

REFUND_ENDPOINT = "/orders/{id}/refund-requests"

PATHS_TO = {
    "PENDING": (),
    "CONFIRMED": ("CONFIRMED",),
    "SHIPPED": ("CONFIRMED", "SHIPPED"),
    "DELIVERED": ("CONFIRMED", "SHIPPED", "DELIVERED"),
    "CANCELLED": ("CANCELLED",),
}


def _order_at(status):
    oid = create_order().json()["id"]
    for step in PATHS_TO[status]:
        _advance(oid, step)
    return oid


@pytest.mark.parametrize("paid", ["CONFIRMED", "SHIPPED"])
def test_cancelling_a_paid_order_points_to_the_refund_endpoint(paid):
    oid = _order_at(paid)
    before = client.get(f"/orders/{oid}").json()

    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED"})

    assert r.status_code == 422
    assert REFUND_ENDPOINT in r.json()["detail"]
    assert client.get(f"/orders/{oid}").json() == before


@pytest.mark.parametrize("target", ["CANCELLED", "CONFIRMED"])
@pytest.mark.parametrize("start", list(PATHS_TO))
def test_the_refunded_flag_is_refused_on_every_status(start, target):
    oid = _order_at(start)
    before = client.get(f"/orders/{oid}").json()

    r = client.patch(f"/orders/{oid}/status", json={"status": target, "refunded": True})

    assert r.status_code == 422
    assert REFUND_ENDPOINT in r.json()["detail"]
    assert client.get(f"/orders/{oid}").json() == before


def test_a_pending_order_cancels_with_the_flag_explicitly_false():
    oid = _order_at("PENDING")

    r = client.patch(f"/orders/{oid}/status", json={"status": "CANCELLED", "refunded": False})

    assert r.status_code == 200
    assert r.json()["status"] == "CANCELLED"
    assert r.json()["refund"] is None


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
# Refund grant: the internal-only path the refund pipeline uses to have
# update_status record a refund it has already decided (research R1).
# ---------------------------------------------------------------------------

from fastapi import HTTPException  # noqa: E402

from app.models import OrderStatus, RefundGrant, RefundGround, UpdateStatusRequest  # noqa: E402
from app.order_router import refund_ineligibility_detail, update_status  # noqa: E402


def _grant(**overrides):
    fields = {"amount": 19.98, "ground": RefundGround.DAMAGED, "reply": "refunded", "idempotency_key": "k1"}
    return RefundGrant(**{**fields, **overrides})


def _cancel(oid, grant):
    return update_status(oid, UpdateStatusRequest(status=OrderStatus.CANCELLED), grant=grant)


@pytest.mark.parametrize("path", [["CONFIRMED"], ["CONFIRMED", "SHIPPED"]])
def test_a_grant_records_the_refund_it_carries(path):
    oid = create_order().json()["id"]
    for s in path:
        _advance(oid, s)

    updated = _cancel(oid, _grant())

    assert OrderStatus.CANCELLED == updated.status
    assert 19.98 == updated.refund.amount
    assert RefundGround.DAMAGED == updated.refund.ground
    assert "refunded" == updated.refund.reply
    assert "k1" == updated.refund.idempotency_key
    assert store.orders[oid] == updated


def test_a_grant_on_a_pending_order_is_refused_and_nothing_changes():
    oid = create_order().json()["id"]
    before = store.orders[oid]

    with pytest.raises(HTTPException) as err:
        _cancel(oid, _grant())

    assert 422 == err.value.status_code
    assert store.orders[oid] == before


def test_a_grant_on_a_non_cancel_transition_is_refused_and_nothing_changes():
    oid = create_order().json()["id"]
    _advance(oid, "CONFIRMED")
    before = store.orders[oid]

    with pytest.raises(HTTPException) as err:
        update_status(oid, UpdateStatusRequest(status=OrderStatus.SHIPPED), grant=_grant())

    assert 422 == err.value.status_code
    assert store.orders[oid] == before


def test_the_grant_parameter_is_not_part_of_the_public_api():
    params = app.openapi()["paths"]["/orders/{order_id}/status"]["patch"].get("parameters", [])
    assert "grant" not in {p["name"] for p in params}


def test_a_grant_cannot_carry_no_ground_or_a_zero_amount():
    with pytest.raises(ValueError):
        _grant(ground=RefundGround.NO_GROUND)
    with pytest.raises(ValueError):
        _grant(amount=0)


def _order_in(path, price=9.99):
    payload = {"customer_name": "Alice", "items": [{**ITEM, "quantity": 1, "unit_price": price}]}
    oid = client.post("/orders", json=payload).json()["id"]
    for s in path:
        _advance(oid, s)
    return store.orders[oid]


def test_refund_ineligibility_detail_matches_the_existing_messages():
    assert "Cannot refund a PENDING order — no payment has been captured yet." == refund_ineligibility_detail(_order_in([]))
    assert (
        "Cannot transition from DELIVERED to CANCELLED. Allowed next states: ['none — terminal state']"
        == refund_ineligibility_detail(_order_in(["CONFIRMED", "SHIPPED", "DELIVERED"]))
    )
    cancelled = _order_in([])
    _advance(cancelled.id, "CANCELLED")
    assert (
        "Cannot transition from CANCELLED to CANCELLED. Allowed next states: ['none — terminal state']"
        == refund_ineligibility_detail(store.orders[cancelled.id])
    )


@pytest.mark.parametrize("path", [["CONFIRMED"], ["CONFIRMED", "SHIPPED"]])
def test_a_paid_order_with_a_real_total_is_eligible(path):
    assert refund_ineligibility_detail(_order_in(path, price=0.01)) is None


@pytest.mark.parametrize("price", [0.0, 0.005])
def test_a_paid_order_below_one_cent_is_not_eligible(price):
    order = _order_in(["CONFIRMED", "SHIPPED"], price=price)
    assert "Cannot refund an order whose total is below 0.01." == refund_ineligibility_detail(order)


def test_two_concurrent_grants_record_exactly_one_refund(monkeypatch):
    """Without serialisation both threads read SHIPPED, both pass the
    state check, and the second write overwrites the first refund."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    oid = _order_in(["CONFIRMED", "SHIPPED"]).id
    barrier = threading.Barrier(2, timeout=2)

    class BarrierDict(dict):
        def get(self, key, default=None):
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass  # expected once update_status serialises: the other thread never arrives
            return super().get(key, default)

    monkeypatch.setattr(store, "orders", BarrierDict(store.orders))

    def attempt(n):
        try:
            return _cancel(oid, _grant(idempotency_key=f"k{n}"))
        except HTTPException as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [1, 2]))

    winners = [r for r in results if not isinstance(r, HTTPException)]
    losers = [r for r in results if isinstance(r, HTTPException)]
    assert 1 == len(winners)
    assert [422] == [e.status_code for e in losers]
    assert winners[0].refund == store.orders[oid].refund
