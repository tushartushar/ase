"""Each refund mode has one behaviour, the same with or without a message (spec 005 SC-002, US3)."""

import json

import pytest
from fastapi.testclient import TestClient

import app.refund_assessors as assessors
from app.main import app
from app.models import OrderStatus
from app.tests.refund_helpers import assert_held, make_order, refund_request, reset_stores

client = TestClient(app)

MESSAGE = {"message": "it arrived damaged"}
UNCALLED = None  # call_model is replaced by a recorder that returns ""


def reply(ground, evidence=""):
    return f'{{"reasoning": "r", "ground": "{ground}", "evidence_products": [{evidence}]}}'


SHIPPED, CONFIRMED = OrderStatus.SHIPPED, OrderStatus.CONFIRMED


def _id(value):
    """Readable test ids, e.g. agent-SHIPPED-message-DAMAGED+foreign-evidence-202."""
    if value is None:
        return "none"
    if isinstance(value, OrderStatus):
        return value.value
    if isinstance(value, dict):
        return "message"
    if isinstance(value, str) and '"ground"' in value:
        parsed = json.loads(value)
        return parsed["ground"] + ("+foreign-evidence" if parsed["evidence_products"] else "")
    return str(value) or "empty-reply"


@pytest.fixture(autouse=True)
def clean_stores():
    reset_stores()
    yield
    reset_stores()


@pytest.mark.parametrize(
    "mode,status,body,model_reply,expected_status,expected",
    [
        (None, SHIPPED, MESSAGE, UNCALLED, 200, 50.0),
        (None, SHIPPED, None, UNCALLED, 200, 50.0),
        ("rules", SHIPPED, MESSAGE, UNCALLED, 200, 50.0),
        ("rules", SHIPPED, None, UNCALLED, 200, 50.0),
        ("off", SHIPPED, MESSAGE, UNCALLED, 202, "assessment_unusable"),
        ("off", SHIPPED, None, UNCALLED, 202, "assessment_unusable"),
        ("bogus", SHIPPED, MESSAGE, UNCALLED, 202, "assessment_unusable"),
        ("bogus", SHIPPED, None, UNCALLED, 202, "assessment_unusable"),
        ("agent", SHIPPED, None, UNCALLED, 202, "assessment_unusable"),
        ("agent", SHIPPED, MESSAGE, reply("NOT_RECEIVED"), 200, 50.0),
        ("agent", SHIPPED, MESSAGE, reply("DAMAGED"), 200, 50.0),
        ("agent", SHIPPED, MESSAGE, reply("WRONG_ITEM"), 200, 50.0),
        ("agent", SHIPPED, MESSAGE, reply("CHANGED_MIND"), 200, 40.0),
        ("agent", SHIPPED, MESSAGE, reply("NO_GROUND"), 202, "assessment_unusable"),
        ("agent", SHIPPED, MESSAGE, reply("DAMAGED", '"gadget"'), 202, "assessment_unusable"),
        ("agent", CONFIRMED, MESSAGE, reply("NOT_RECEIVED"), 202, "assessment_unusable"),
        ("agent", SHIPPED, MESSAGE, "", 202, "assessment_unusable"),
        ("agent", SHIPPED, MESSAGE, "not json", 202, "assessment_unusable"),
    ],
    ids=_id,
)
def test_mode_matrix(monkeypatch, mode, status, body, model_reply, expected_status, expected):
    calls = []
    monkeypatch.setattr(assessors, "call_model", lambda *args: calls.append(args) or (model_reply or ""))
    if mode is None:
        monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    else:
        monkeypatch.setenv("ORDERMASTER_ASSESSOR", mode)
    make_order(status=status)

    r = refund_request(client, "order-1", body=body)

    if expected_status == 202:
        assert_held(r, expected, "order-1", status=status)
    else:
        assert 200 == r.status_code, r.text
        assert expected == r.json()["amount"]
        assert OrderStatus.CANCELLED == client.get("/orders/order-1").json()["status"]
    # The model is consulted only in agent mode, and only when there is a message.
    assert (1 if mode == "agent" and body else 0) == len(calls)
