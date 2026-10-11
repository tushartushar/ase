"""Replay behaviour of POST /orders/{id}/refund-requests (spec FR-008, FR-008a, FR-008b)."""

import pytest
from fastapi.testclient import TestClient

import app.resolution.service as service
import app.resolution.store as resolution_store
from app.main import app
from app.models import OrderStatus
from app.tests.refund_helpers import assert_held, make_order, refund_request, reset_stores

client = TestClient(app)

K1 = "11111111-1111-4111-8111-111111111111"
K2 = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def clean_stores(monkeypatch):
    monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    reset_stores()
    yield
    reset_stores()


ASSESSOR_CALLS = []


@pytest.fixture(autouse=True)
def replays_never_assess():
    ASSESSOR_CALLS.clear()
    yield
    assert [] == ASSESSOR_CALLS, "a replay must not consult the assessor"


def forbid_assessment(monkeypatch):
    monkeypatch.setattr(service, "get_assessor", lambda: lambda order, reason: ASSESSOR_CALLS.append(reason))


@pytest.mark.parametrize("repeat_key", [K1, K2, None])
def test_a_refunded_order_replays_its_original_response_whatever_the_key(monkeypatch, repeat_key):
    make_order()
    first = refund_request(client, "order-1", key=K1, body={"message": "it arrived damaged"})
    assert 200 == first.status_code
    forbid_assessment(monkeypatch)

    again = refund_request(client, "order-1", key=repeat_key, body={"message": "something else entirely"})

    assert 200 == again.status_code
    assert first.json() == again.json()


def test_a_same_key_retry_of_a_held_request_returns_the_same_review(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    first = refund_request(client, "order-1", key=K1)
    assert_held(first, "assessment_unusable", "order-1")
    forbid_assessment(monkeypatch)

    again = refund_request(client, "order-1", key=K1)

    assert_held(again, "assessment_unusable", "order-1")
    assert first.json()["review_id"] == again.json()["review_id"]
    assert 1 == len(resolution_store.hold_and_review)


def test_a_new_key_on_a_held_order_is_evaluated_again(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    first = refund_request(client, "order-1", key=K1)

    again = refund_request(client, "order-1", key=K2)

    assert_held(again, "assessment_unusable", "order-1")
    assert first.json()["review_id"] != again.json()["review_id"]
    assert 2 == len(resolution_store.hold_and_review)


def test_no_key_on_a_held_order_is_evaluated_again(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    refund_request(client, "order-1")
    refund_request(client, "order-1")

    assert 2 == len(resolution_store.hold_and_review)


def test_a_key_is_scoped_to_its_order(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order("order-1")
    make_order("order-2")
    held = refund_request(client, "order-1", key=K1)
    monkeypatch.delenv("ORDERMASTER_ASSESSOR")

    other = refund_request(client, "order-2", key=K1)

    assert 202 == held.status_code
    assert 200 == other.status_code


def test_a_refund_by_any_request_wins_over_an_earlier_hold(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    refund_request(client, "order-1", key=K1)
    monkeypatch.delenv("ORDERMASTER_ASSESSOR")
    refunded = refund_request(client, "order-1", key=K2)
    assert 200 == refunded.status_code

    retry = refund_request(client, "order-1", key=K1)

    assert 200 == retry.status_code
    assert refunded.json() == retry.json()


def test_a_held_replay_survives_the_order_moving_on(monkeypatch):
    """Replay runs before eligibility (research R3)."""
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    held = refund_request(client, "order-1", key=K1)
    client.patch("/orders/order-1/status", json={"status": "DELIVERED"})

    retry = refund_request(client, "order-1", key=K1)

    assert_held(retry, "assessment_unusable", "order-1", status=OrderStatus.DELIVERED)
    assert held.json() == retry.json()
