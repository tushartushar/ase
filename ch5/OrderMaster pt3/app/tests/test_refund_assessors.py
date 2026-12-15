"""The assessor strategies in app/refund_assessors.py.

``call_model`` is monkeypatched throughout, so these tests run without the
provider SDK installed. ``test_agent_assessor.py`` covers ``call_model``.
"""

from datetime import datetime, timezone

import pytest

import app.refund_assessors as assessors
from app.models import Order, OrderItem, OrderStatus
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


def reply_with(monkeypatch, raw):
    calls = []

    def fake(prompt, model, timeout_s):
        calls.append(prompt)
        return raw

    monkeypatch.setattr(assessors, "call_model", fake)
    return calls


def test_rule_based_assessor_refunds_a_shipped_order_in_full():
    assessment = assessors.rule_based_assessor()(make_order(), None)
    assert RefundGround.UNASSESSED == assessment.ground
    assert assessment.assessed


def test_rule_based_assessor_has_nothing_to_refund_on_a_pending_order():
    assessment = assessors.rule_based_assessor()(make_order(OrderStatus.PENDING), None)
    assert assessment.assessed is False


def test_no_assessor_never_assesses():
    assert assessors.no_assessor()(make_order(), "it broke").assessed is False


def test_stub_assessor_returns_the_canned_assessment():
    canned = RefundAssessment(ground=RefundGround.DAMAGED)
    assert assessors.stub_assessor(canned)(make_order(), "anything") is canned


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_agent_assessor_skips_the_model_without_a_reason(monkeypatch, reason):
    calls = reply_with(monkeypatch, "unused")
    assessment = assessors.agent_assessor()(make_order(), reason)
    assert assessment == RefundAssessment.none("No reason supplied.")
    assert [] == calls


@pytest.mark.parametrize(
    "raw",
    ["not json", "", '{"ground": "LOST_IN_SPACE"}', '{"reasoning": "no ground key"}', "[1, 2]"],
)
def test_agent_assessor_treats_an_unusable_reply_as_no_assessment(monkeypatch, raw):
    reply_with(monkeypatch, raw)
    assessment = assessors.agent_assessor()(make_order(), "it broke")
    assert assessment == RefundAssessment.none("Unparseable reply.")


def test_agent_assessor_parses_a_valid_reply_with_evidence(monkeypatch):
    calls = reply_with(
        monkeypatch,
        '{"reasoning": "arrived broken", "ground": "DAMAGED", "evidence_products": ["widget"]}',
    )
    assessment = assessors.agent_assessor()(make_order(), "  the widget arrived broken  ")
    assert RefundGround.DAMAGED == assessment.ground
    assert ["widget"] == assessment.evidence_products
    assert "arrived broken" == assessment.reasoning
    assert "the widget arrived broken" in calls[0]
    assert "widget" in calls[0]


def test_agent_assessor_defaults_missing_fields(monkeypatch):
    reply_with(monkeypatch, '{"ground": "CHANGED_MIND"}')
    assessment = assessors.agent_assessor()(make_order(), "do not want it")
    assert RefundGround.CHANGED_MIND == assessment.ground
    assert [] == assessment.evidence_products
    assert "" == assessment.reasoning


@pytest.mark.parametrize(
    "raw",
    [
        '```json\n{"ground": "WRONG_ITEM"}\n```',
        '```\n{"ground": "WRONG_ITEM"}\n```',
    ],
)
def test_agent_assessor_unwraps_code_fenced_replies(monkeypatch, raw):
    reply_with(monkeypatch, raw)
    assert RefundGround.WRONG_ITEM == assessors.agent_assessor()(make_order(), "wrong thing").ground


def test_agent_assessor_truncates_long_reasoning(monkeypatch):
    reply_with(monkeypatch, '{"ground": "DAMAGED", "reasoning": "' + "x" * 900 + '"}')
    assert 500 == len(assessors.agent_assessor()(make_order(), "broken").reasoning)
