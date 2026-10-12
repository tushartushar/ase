"""Two simultaneous refund requests for one order record exactly one refund."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import app.resolution.service as service
import app.store as store
from app.main import app
from app.refund_seam import RefundAssessment, RefundGround
from app.tests.refund_helpers import make_order, refund_request, reset_stores


@pytest.fixture(autouse=True)
def clean_stores(monkeypatch):
    monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    reset_stores()
    yield
    reset_stores()


def test_concurrent_requests_share_one_refund(monkeypatch):
    barrier = threading.Barrier(2, timeout=5)

    def waits_for_the_other_request(order, reason):
        barrier.wait()  # both requests have passed every pre-execution stage
        return RefundAssessment(ground=RefundGround.DAMAGED)

    monkeypatch.setattr(service, "get_assessor", lambda *_: waits_for_the_other_request)
    make_order()

    def submit(_):
        return refund_request(TestClient(app), "order-1", body={"message": "it arrived damaged"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(submit, [1, 2]))

    assert [200, 200] == [r.status_code for r in responses]
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["refund_id"] == store.orders["order-1"].refund.refund_id
