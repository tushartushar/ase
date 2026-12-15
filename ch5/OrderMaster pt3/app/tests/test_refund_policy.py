"""Mode selection and verification in app/refund_policy.py."""

from datetime import datetime, timezone

import pytest

import app.refund_assessors as assessors
from app import ladder
from app.models import Order, OrderItem, OrderStatus
from app.refund_policy import Rejection, get_assessor, verify
from app.refund_seam import RefundAssessment, RefundGround


def make_order(status=OrderStatus.SHIPPED):
    now = datetime.now(timezone.utc)
    return Order(
        id="order-1",
        customer_name="Ada",
        items=[OrderItem(product="widget", quantity=1, unit_price=50.0)],
        status=status,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture(autouse=True)
def no_model_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(assessors, "call_model", lambda *args: calls.append(args) or "")
    yield
    assert [] == calls, "call_model must not be called"


# ---------------------------------------------------------------------------
# get_assessor
# ---------------------------------------------------------------------------

def test_unset_mode_uses_the_rules(monkeypatch):
    monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    assert RefundGround.UNASSESSED == get_assessor()(make_order(), None).ground


def test_rules_mode_uses_the_rules(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "rules")
    assert RefundGround.UNASSESSED == get_assessor()(make_order(), None).ground


def test_off_mode_returns_no_assessment(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    assert get_assessor()(make_order(), "anything").assessed is False


def test_agent_mode_without_a_reason_makes_no_model_call(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "agent")
    assessment = get_assessor()(make_order(), None)
    assert assessment == RefundAssessment.none("No reason supplied.")


def test_recommend_mode_uses_the_agent_and_skips_the_model_without_a_reason(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "recommend")
    assert RefundAssessment.none("No reason supplied.") == get_assessor()(make_order(), None)


def test_the_assessor_follows_the_active_rung_including_an_override(monkeypatch):
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "agent")
    ladder.set_override(ladder.Rung.RULES)
    try:
        assert RefundGround.UNASSESSED == get_assessor()(make_order(), None).ground
    finally:
        ladder.clear_override()


@pytest.mark.parametrize("mode", ["bogus", "", "RULES", "Agent"])
def test_an_unknown_mode_fails_closed(monkeypatch, mode):
    """Spec 005 FR-009: a mistyped mode must not quietly turn into the rules."""
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", mode)
    assert get_assessor()(make_order(), "it broke").assessed is False


# ---------------------------------------------------------------------------
# verify
# ---------------------------------------------------------------------------

def test_verify_rejects_evidence_naming_a_product_not_on_the_order():
    assessment = RefundAssessment(ground=RefundGround.DAMAGED, evidence_products=["gadget"])
    with pytest.raises(Rejection) as err:
        verify(assessment, make_order())
    assert "evidence_not_on_order" == err.value.predicate


def test_verify_rejects_a_shipment_ground_on_an_order_that_never_shipped():
    assessment = RefundAssessment(ground=RefundGround.NOT_RECEIVED)
    with pytest.raises(Rejection) as err:
        verify(assessment, make_order(OrderStatus.CONFIRMED))
    assert "ground_impossible_for_status" == err.value.predicate


def test_verify_accepts_a_possible_ground_with_evidence_on_the_order():
    assessment = RefundAssessment(ground=RefundGround.DAMAGED, evidence_products=["widget"])
    verify(assessment, make_order())  # does not raise
