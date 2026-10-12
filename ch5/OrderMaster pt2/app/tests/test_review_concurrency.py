"""Approve and reject racing on one entry: exactly one decision wins (spec 004 FR-013, research R6)."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import app.resolution.service as service
import app.resolution.store as resolution_store
import app.store as store
from app.main import app
from app.tests.refund_helpers import make_order, refund_request, reset_stores, review


@pytest.fixture(autouse=True)
def kill_switch(monkeypatch):
    reset_stores()
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    yield
    reset_stores()


def test_approve_and_reject_cannot_both_win(monkeypatch):
    make_order()
    entry_id = refund_request(TestClient(app), "order-1").json()["review_id"]
    started, release = threading.Event(), threading.Event()
    real_update_status = service.update_status

    def slow_update_status(*args, **kwargs):
        started.set()
        release.wait(timeout=2)
        return real_update_status(*args, **kwargs)

    monkeypatch.setattr(service, "update_status", slow_update_status)

    def do_approve():
        return review(TestClient(app), "POST", f"/review-entries/{entry_id}/approve", body={"ground": "DAMAGED"})

    def do_reject():
        started.wait(timeout=2)
        return review(TestClient(app), "POST", f"/review-entries/{entry_id}/reject", body={"reason": "dup"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        approving = pool.submit(do_approve)
        rejecting = pool.submit(do_reject)
        time.sleep(0.1)
        release.set()
        results = [approving.result(), rejecting.result()]

    assert 1 == [r.status_code for r in results].count(200)
    decision = resolution_store.hold_and_review[0].decision
    refund = store.orders["order-1"].refund
    # The order and the entry agree: approved <=> refunded, with the same refund.
    assert (decision.kind == "approve") is (refund is not None)
    assert decision.refund_id == getattr(refund, "refund_id", None)
