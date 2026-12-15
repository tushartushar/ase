"""Import-run endpoints: delegation, refusals and tenancy (spec 007 FR-008, FR-022, FR-039, research R7).

Contract conformance is proven in test_import_runs_contract.py.
"""

import pytest

import app.catalog.store as catalog_store
from app.import_agent.gateway import turn
from app.imports import seed
from app.imports.driver import run_lock
from app.imports.sheet import MAX_ROWS
from app.main import build_import_agent, seed_if_asked
from app.import_agent.gateway import AnthropicGateway, ScriptedGateway
from app.tests.import_helpers import act, call, create_run, get, messy_script, reset_import_stores, scripted
import app.imports.store as import_store


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def test_create_get_and_trajectory():
    with scripted(*messy_script()) as (client, _):
        created = create_run(client, seed.MESSY_SHEET)
        fetched = get(client, created.json()["id"])
        trajectory = get(client, created.json()["id"], suffix="/trajectory")
    assert (201, 200, 200) == (created.status_code, fetched.status_code, trajectory.status_code)
    assert created.json() == fetched.json()
    run = fetched.json()
    assert ("Larkspur Outdoor", "act_with_approval", 4, None, None) == (
        run["supplier"], run["rung"], run["turns_used"], run["notification"], run["publish_outcome"])
    assert {"run_id", "agent_release", "entries"} == set(trajectory.json())


@pytest.mark.parametrize("sheet,detail", [
    ("sku,title\n", "no rows"),
    ("sku\n" + "x\n" * (MAX_ROWS + 1), "the limit is 2000"),
    ("sku,sku\n1,2\n", "duplicate headers"),
])
def test_an_unusable_sheet_is_refused_with_409_and_no_run_is_created(sheet, detail):
    with scripted() as (client, gateway):
        r = create_run(client, sheet)
    assert 409 == r.status_code and detail in r.json()["detail"]
    assert ({}, []) == (import_store.runs, gateway.calls)


@pytest.mark.parametrize("body", [
    {"supplier": "S", "instruction": "I"},
    {"supplier": " ", "instruction": "I", "sheet_csv": "a\n1\n"},
    {"supplier": "S", "instruction": "I", "sheet_csv": "a\n1\n", "tenant_id": "x"},
])
def test_a_malformed_body_is_refused(body):
    with scripted() as (client, _):
        assert 422 == client.post("/import-runs", headers={"X-Tenant-Id": "demo"}, json=body).status_code


@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None), ("GET", "/trajectory", None), ("POST", "/answers", {"answer": "x"}),
    ("POST", "/send-back", {"comment": "x"}), ("POST", "/publish", {"batch_hash": "0" * 64}), ("POST", "/discard", None),
])
def test_another_tenants_run_is_not_found(method, suffix, body):
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        r = client.request(method, f"/import-runs/{run['id']}{suffix}", headers={"X-Tenant-Id": "other"}, json=body)
    assert 404 == r.status_code


def test_a_blank_tenant_is_malformed():
    with scripted() as (client, _):
        assert 422 == get(client, "anything", tenant=" ").status_code
        assert 422 == create_run(client, seed.MESSY_SHEET, tenant=" ").status_code


def test_a_request_on_a_busy_run_is_refused():
    """Quickstart A13: one request at a time per run; the other gets 409 at once."""
    with scripted(*messy_script()[:2], turn(call("ask_merchant", question="?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        with run_lock(run["id"]):
            busy = act(client, run["id"], "answers", body={"answer": "yes"})
        assert 409 == busy.status_code
        assert "busy" in busy.json()["detail"]


def test_discarding_a_run_another_request_is_driving_is_refused():
    """Spec Assumptions: a WORKING run's lock is held by its request."""
    with scripted(*messy_script()[:2], turn(call("ask_merchant", question="?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        drafts = [p.id for p in catalog_store.products.values() if p.batch_id == run["id"]]
        with run_lock(run["id"]):
            busy = act(client, run["id"], "discard")
    assert 409 == busy.status_code
    assert drafts == [p.id for p in catalog_store.products.values() if p.batch_id == run["id"]]


def test_the_composition_root_builds_the_agent_and_the_seed():
    real = build_import_agent({})
    fuzz = build_import_agent({"ORDERMASTER_IMPORT_AGENT": "scripted-finish"})
    assert isinstance(real.gateway, AnthropicGateway) and isinstance(fuzz.gateway, ScriptedGateway)
    assert (40, 2) == (real.turn_budget, fuzz.turn_budget)
    reset_import_stores()
    seed_if_asked({})
    assert {} == import_store.runs
    seed_if_asked({"ORDERMASTER_SEED_DEMO": "1"})
    assert {"fuzz-run-review", "fuzz-run-awaiting"} == set(import_store.runs)
    assert 60 == sum(p.tenant_id == "demo" for p in catalog_store.products.values())
