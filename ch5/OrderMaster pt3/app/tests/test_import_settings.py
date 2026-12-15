"""The tenant's import rung (spec 007 FR-030, US5-1)."""

import pytest

from app.imports import seed
from app.tests.import_helpers import create_run, messy_script, reset_import_stores, scripted, set_rung


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def rung_of(client, tenant="demo"):
    return client.get("/import-settings", headers={"X-Tenant-Id": tenant}).json()["rung"]


def test_the_default_is_act_with_approval():
    with scripted() as (client, _):
        assert "act_with_approval" == rung_of(client)


def test_the_rung_can_move_in_either_direction_and_a_run_keeps_its_own():
    with scripted(*messy_script()) as (client, _):
        assert {"rung": "saved_mapping"} == set_rung(client, "saved_mapping").json()
        assert {"rung": "act_and_notify"} == set_rung(client, "act_and_notify").json()
        set_rung(client, "act_with_approval")
        run = create_run(client, seed.MESSY_SHEET).json()
        set_rung(client, "off")
        again = client.get(f"/import-runs/{run['id']}", headers={"X-Tenant-Id": "demo"}).json()
        assert ("act_with_approval", "off") == (again["rung"], rung_of(client))


def test_an_unknown_rung_is_refused():
    with scripted() as (client, _):
        assert 422 == set_rung(client, "everything").status_code
        assert 422 == client.put("/import-settings", headers={"X-Tenant-Id": "demo"},
                                 json={"rung": "off", "x": 1}).status_code


def test_settings_are_per_tenant():
    with scripted() as (client, _):
        set_rung(client, "off")
        assert ("off", "act_with_approval") == (rung_of(client), rung_of(client, "other"))


def test_a_blank_tenant_is_malformed():
    with scripted() as (client, _):
        assert 422 == client.get("/import-settings", headers={"X-Tenant-Id": " "}).status_code
        assert 422 == set_rung(client, "off", tenant=" ").status_code
