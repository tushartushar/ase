"""GET /ladder and PUT /ladder/override (spec 004 US3, FR-016 to FR-018)."""

import pytest
from fastapi.testclient import TestClient

import app.refund_assessors as assessors
import app.resolution.service as service
import app.resolution.store as resolution_store
import app.store as store
from app import ladder
from app.ladder import Rung
from app.main import app
from app.tests.refund_helpers import assert_held, make_order, refund_request, reset_stores

client = TestClient(app)

ORDER = ["kill_switch", "rules", "recommend", "agent"]


@pytest.fixture(autouse=True)
def agent_configured(monkeypatch):
    reset_stores()
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "agent")
    yield
    reset_stores()


def override(rung):
    return client.put("/ladder/override", json={"rung": rung})


def test_the_report_names_the_active_and_configured_rungs():
    assert {"active": "agent", "configured": "agent", "override": None} == client.get("/ladder").json()


def test_an_override_takes_effect_for_the_next_request():
    make_order()

    r = override("kill_switch")

    assert 200 == r.status_code
    assert {"active": "kill_switch", "configured": "agent", "override": "kill_switch"} == r.json()
    assert_held(refund_request(client, "order-1"), "kill_switch", "order-1")


def test_an_upward_override_is_refused_and_changes_nothing():
    override("rules")
    before = client.get("/ladder").json()

    r = override("agent")

    assert 409 == r.status_code
    assert before == client.get("/ladder").json()


def test_overriding_to_the_active_rung_changes_nothing():
    r = override("agent")

    assert 200 == r.status_code
    assert {"active": "agent", "configured": "agent", "override": None} == r.json()


@pytest.mark.parametrize("body", [{"rung": "off"}, {"rung": "AGENT"}, {}])
def test_a_malformed_override_is_refused(body):
    assert 422 == client.put("/ladder/override", json=body).status_code
    assert client.get("/ladder").json()["override"] is None


PAIRS = [(a, b) for a in ORDER for b in ORDER if a != b]


@pytest.mark.parametrize("start,target", PAIRS, ids=[f"{a}->{b}" for a, b in PAIRS])
def test_every_downward_move_is_accepted_and_every_upward_move_refused(start, target):
    """SC-008: 6 downward pairs accepted, 6 upward pairs refused."""
    override(start)

    r = override(target)

    expected = 200 if ORDER.index(target) < ORDER.index(start) else 409
    assert expected == r.status_code
    assert (target if expected == 200 else start) == client.get("/ladder").json()["active"]


def test_a_restart_clears_the_override():
    override("kill_switch")

    ladder.clear_override()  # what a restart does

    assert client.get("/ladder").json()["override"] is None


def test_a_rung_change_leaves_existing_entries_untouched(monkeypatch):
    """FR-015."""
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "off")
    make_order()
    refund_request(client, "order-1", body={"message": "it arrived damaged"})
    before = [e.model_dump() for e in resolution_store.hold_and_review]
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "agent")

    override("recommend")
    override("rules")

    assert before == [e.model_dump() for e in resolution_store.hold_and_review]


def test_an_override_racing_a_recommend_request_never_pays(monkeypatch):
    """Research R2: the rung is read once; an override landing before the
    assessor is fetched can only make a recommend-rung request hold."""
    monkeypatch.setenv("ORDERMASTER_ASSESSOR", "recommend")
    monkeypatch.setattr(assessors, "call_model", lambda *a: '{"ground": "DAMAGED", "evidence_products": []}')

    def lower_then_assess(*_):
        ladder.set_override(Rung.RULES)
        return assessors.agent_assessor()

    monkeypatch.setattr(service, "get_assessor", lower_then_assess)
    make_order()

    r = refund_request(client, "order-1", body={"message": "it arrived damaged"})

    assert_held(r, "recommendation", "order-1")
    assert store.orders["order-1"].refund is None
    assert "rules" == client.get("/ladder").json()["active"]
