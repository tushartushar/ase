"""Adding an assessor or a rung takes a small, predictable change (spec 006 US2, US3, SC-003).

Each throwaway assessor or rung exists only in these tests. It is put in place
by replacing app.rungs.LADDER, which the ladder and the pipeline read at call
time. Nothing in app/resolution/service.py is edited to make them work.
"""

import ast
import inspect

import pytest
from fastapi.testclient import TestClient

import app.refund_assessors as assessors
import app.resolution.service as service
import app.rungs as rungs
import app.store as store
from app import ladder
from app.main import app
from app.models import OrderStatus, RefundGround
from app.refund_policy import get_assessor
from app.refund_seam import RefundAssessment
from app.rungs import Agent, KillSwitch, Recommend, Rules
from app.tests.refund_helpers import assert_held, make_order, refund_request, reset_stores, seed_entry

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("ORDERMASTER_ASSESSOR", raising=False)
    reset_stores()
    yield
    reset_stores()


# ---------------------------------------------------------------------------
# US2: a new assessor. In production code it is the assessor function plus one
# line in a rung's assessor(); here a subclass stands in for that one line.
# ---------------------------------------------------------------------------

def with_assessor(monkeypatch, judgment):
    class StubRules(Rules):
        def assessor(self):
            return lambda order, reason: judgment

    monkeypatch.setattr(rungs, "LADDER", (KillSwitch(), StubRules(), Recommend(), Agent()))


def test_a_new_assessor_needs_one_policy_reference(monkeypatch):
    with_assessor(monkeypatch, RefundAssessment(ground=RefundGround.DAMAGED))
    make_order()

    r = refund_request(client, "order-1")

    assert 200 == r.status_code, r.text
    assert ("DAMAGED", 50.0) == (r.json()["ground"], r.json()["amount"])


def test_a_new_assessors_unusable_judgment_is_held_as_today(monkeypatch):
    with_assessor(monkeypatch, RefundAssessment.none("x"))
    make_order()

    assert_held(refund_request(client, "order-1"), "assessment_unusable", "order-1")


# ---------------------------------------------------------------------------
# US3: a new rung, "shadow", between rules and recommend.
# ---------------------------------------------------------------------------

class Shadow(Rules):
    """Pays like the rules; exists only to prove a rung can be added."""

    name = "shadow"
    config_values = ("shadow",)


def insert_shadow(monkeypatch):
    monkeypatch.setattr(rungs, "LADDER", (KillSwitch(), Rules(), Shadow(), Recommend(), Agent()))


def test_a_new_rung_runs_without_pipeline_changes(monkeypatch):
    insert_shadow(monkeypatch)
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "shadow")
    make_order()

    r = refund_request(client, "order-1")

    assert 200 == r.status_code, r.text
    assert 50.0 == r.json()["amount"]
    assert "shadow" == client.get("/ladder").json()["active"]


def test_inserting_a_rung_keeps_names_and_shifts_positions(monkeypatch):
    entry = seed_entry(trigger="recommendation", rung_name="recommend")
    assert 3 == entry.rung

    insert_shadow(monkeypatch)

    assert "recommend" == entry.rung_name
    assert 4 == entry.rung
    assert 5 == ladder.position("agent")


def test_the_override_still_refuses_upward_moves_with_a_new_rung(monkeypatch):
    insert_shadow(monkeypatch)
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "agent")

    lowered = client.put("/ladder/override", json={"rung": "shadow"})
    raised = client.put("/ladder/override", json={"rung": "recommend"})

    assert 200 == lowered.status_code
    assert 409 == raised.status_code
    assert "shadow" == client.get("/ladder").json()["active"]


def test_the_assessor_and_the_hooks_come_from_one_rung_read(monkeypatch):
    """FR-006: an override landing after the rung is read cannot change which
    assessor is used. Were the rung read twice, this request would be paid by
    the rules at 50.0 instead of held as a recommendation."""
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "recommend")
    calls = []
    monkeypatch.setattr(assessors, "call_model",
                        lambda *a: calls.append(a) or '{"ground": "DAMAGED", "evidence_products": []}')

    def lower_then_resolve(policy=None):
        ladder.set_override_name("rules")
        return get_assessor(policy)  # the real one, with the policy it was given

    monkeypatch.setattr(service, "get_assessor", lower_then_resolve)
    make_order()

    r = refund_request(client, "order-1", body={"message": "it arrived damaged"})

    assert_held(r, "recommendation", "order-1")
    assert 1 == len(calls)
    assert "rules" == client.get("/ladder").json()["active"]
    assert store.orders["order-1"].refund is None


def test_the_pipeline_names_no_rung():
    """SC-005: what each rung does lives only in app/rungs.py."""
    source = inspect.getsource(service.process_refund_request)
    literals = {n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}

    assert "Rung." not in source
    assert set() == literals & {p.name for p in rungs.LADDER}


@pytest.mark.parametrize("value", ["off", "AGENT", 5])
def test_an_unknown_rung_gets_exactly_the_004_validation_error(value):
    """FR-001: validating against the ladder (FR-008) must not change the
    response body. This is the body the 004 fixed list produced, captured from
    commit f877310."""
    r = client.put("/ladder/override", json={"rung": value})

    expected = "'agent', 'recommend', 'rules' or 'kill_switch'"
    assert 422 == r.status_code
    assert {"detail": [{"type": "literal_error", "loc": ["body", "rung"], "msg": f"Input should be {expected}",
                        "input": value, "ctx": {"expected": expected}}]} == r.json()


def test_each_rung_is_defined_in_at_most_25_lines():
    """SC-004, as a guard rather than a one-time count."""
    source = inspect.getsource(rungs)
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef) and node.name in {type(p).__name__ for p in rungs.LADDER}:
            body = source.splitlines()[node.lineno - 1:node.end_lineno]
            code = [line for line in body if line.strip() and not line.strip().startswith(("#", '"""'))]
            assert len(code) <= 25, f"{node.name} has {len(code)} lines"


def test_an_unknown_rung_name_is_still_refused_by_the_override():
    assert 422 == client.put("/ladder/override", json={"rung": "shadow"}).status_code
    assert OrderStatus.SHIPPED == make_order().status  # nothing else disturbed
