"""POST /orders/{id}/refund.

A thin wrapper over ``update_status``, which makes it the one place where a
framework-resolved dependency has to be passed on by hand.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.models import OrderStatus, UpdateStatusRequest
from app.order_router import update_status
from app.refund_assessors import stub_assessor
from app.refund_policy import get_assessor
from app.refund_seam import RefundAssessment, RefundGround

client = TestClient(app)

KEY_A = "11111111-1111-1111-1111-111111111111"
KEY_B = "22222222-2222-2222-2222-222222222222"


def shipped_order_id() -> str:
    r = client.post(
        "/orders",
        json={
            "customer_name": "Ada",
            "items": [{"product": "widget", "quantity": 2, "unit_price": 50.0}],
        },
    )
    oid = r.json()["id"]
    client.patch(f"/orders/{oid}/status", json={"status": "CONFIRMED"})
    client.patch(f"/orders/{oid}/status", json={"status": "SHIPPED"})
    return oid


def refund(oid: str, key: str, reason: str | None = None):
    kwargs = {"headers": {"Idempotency-Key": key}}
    if reason is not None:
        kwargs["json"] = {"reason": reason}
    return client.post(f"/orders/{oid}/refund", **kwargs)


def test_the_endpoint_issues_a_refund():
    """Regression: the assessor must be resolved before it is called.

    ``refund_order`` invokes ``update_status`` as a plain function, and
    FastAPI only resolves ``Depends`` for requests it routes, so a direct
    caller receives the marker object instead of an assessor.
    """
    r = refund(shipped_order_id(), KEY_A)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "succeeded"
    assert r.json()["amount"] == 100.0


def test_a_replayed_key_returns_the_original_refund():
    """The assessment happens once per key, so a retry cannot produce a
    second, different amount."""
    oid = shipped_order_id()
    first = refund(oid, KEY_A).json()
    second = refund(oid, KEY_A).json()
    assert second == first


def test_a_replay_does_not_consult_the_assessor():
    """Explicitly: the second call must not reach the seam at all."""
    calls: list[str] = []

    def counting(order, reason):
        calls.append(order.id)
        return RefundAssessment(ground=RefundGround.CHANGED_MIND)

    app.dependency_overrides[get_assessor] = lambda: counting
    oid = shipped_order_id()
    assert refund(oid, KEY_A).json()["amount"] == 80.0
    assert refund(oid, KEY_A).json()["amount"] == 80.0
    assert len(calls) == 1
    app.dependency_overrides.clear()


def test_a_different_key_on_a_cancelled_order_is_refused():
    oid = shipped_order_id()
    refund(oid, KEY_A)
    assert refund(oid, KEY_B).status_code == 422


def test_the_endpoint_honours_the_selected_assessor():
    app.dependency_overrides[get_assessor] = lambda: stub_assessor(
        RefundAssessment(ground=RefundGround.CHANGED_MIND)
    )
    r = refund(shipped_order_id(), KEY_A)
    assert r.json()["amount"] == 80.0
    app.dependency_overrides.clear()


def test_the_reason_reaches_the_assessor():
    """The customer's own words are what the assessment is about, so the
    endpoint that issues refunds has to be able to carry them."""
    seen: list[str | None] = []

    def recording(order, reason):
        seen.append(reason)
        return RefundAssessment(ground=RefundGround.CHANGED_MIND)

    app.dependency_overrides[get_assessor] = lambda: recording
    refund(shipped_order_id(), KEY_A, reason="arrived cracked")
    assert seen == ["arrived cracked"]
    app.dependency_overrides.clear()


def test_omitting_the_body_still_works():
    """A caller with no reason to offer gets the behaviour that predates
    any assessment, rather than an error."""
    seen: list[str | None] = []

    def recording(order, reason):
        seen.append(reason)
        return RefundAssessment.none("nothing to read")

    app.dependency_overrides[get_assessor] = lambda: recording
    r = refund(shipped_order_id(), KEY_A)
    assert r.status_code == 200
    assert r.json()["amount"] == 100.0
    assert seen == [None]
    app.dependency_overrides.clear()


def test_a_partial_refund_is_now_reachable_through_the_endpoint():
    app.dependency_overrides[get_assessor] = lambda: stub_assessor(
        RefundAssessment(ground=RefundGround.CHANGED_MIND)
    )
    r = refund(shipped_order_id(), KEY_A, reason="just changed my mind")
    assert r.json()["amount"] == 80.0
    app.dependency_overrides.clear()


def test_reason_survives_on_the_patch_path():
    """Regression: UpdateStatusRequest must keep its ``reason`` field."""
    body = UpdateStatusRequest(status=OrderStatus.CANCELLED, refunded=True,
                               reason="arrived cracked")
    assert body.reason == "arrived cracked"


def test_bulk_cancel_still_works_without_passing_an_assessor():
    """It never refunds, so it never reaches the seam. Documents why the
    direct-call constraint does not bite here."""
    r = client.post("/orders", json={
        "customer_name": "Ada",
        "items": [{"product": "widget", "quantity": 1, "unit_price": 10.0}],
    })
    oid = r.json()["id"]
    out = client.post("/orders/bulk-cancel", json={"order_ids": [oid]})
    assert out.status_code == 200
    assert out.json()["cancelled"] == [oid]


def test_update_status_can_be_called_directly_when_given_an_assessor():
    oid = shipped_order_id()
    updated = update_status(
        oid,
        UpdateStatusRequest(status=OrderStatus.CANCELLED, refunded=True,
                            reason="never turned up", idempotency_key=KEY_A),
        assess=stub_assessor(RefundAssessment(ground=RefundGround.NOT_RECEIVED)),
    )
    assert updated.refund is not None
    assert updated.refund.amount == 100.0
    assert updated.refund.idempotency_key == KEY_A