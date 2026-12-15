"""The import ladder (spec 007 US5, FR-030 to FR-035, research R12)."""

import pytest

import app.catalog.store as catalog_store
import app.imports.store as import_store
from app.catalog.models import ProductStatus
from app.import_agent.gateway import turn
from app.imports import seed
from app.tests.import_helpers import (MESSY_MAPPING, act, call, create_run, get, messy_script, reset_import_stores,
                                      scripted, set_rung)


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def drafts_of(run_id):
    return [p for p in catalog_store.products.values() if p.batch_id == run_id]


def approve_messy_mapping(client):
    """Publish one agent run so Larkspur has an approved mapping (FR-035)."""
    run = create_run(client, seed.MESSY_SHEET).json()
    act(client, run["id"], "publish", body={"batch_hash": run["reviewed_hash"]})
    return run


NEXT_SEASON = seed.MESSY_SHEET.replace("LK-2", "LK-3").replace("LK-5", "LK-7").replace("LK-6", "LK-8") \
    .replace("LK-100,Ridge Shell,Black / M,$41.00,99.99,1,cost increase\n", "") \
    .replace("LK-100,Ridge Shell,Black / XL,$41.00,99.99,1,new size\n", "")


# --- off -------------------------------------------------------------------------------

def test_off_reads_the_template_with_no_model():
    """US5-4."""
    with scripted() as (client, gateway):
        set_rung(client, "off")
        run = create_run(client, seed.TEMPLATE_SHEET).json()
    counts = run["summary"]["counts"]
    assert ("READY_FOR_REVIEW", None, []) == (run["status"], run["agent_release_id"], gateway.calls)
    assert (12, 12, 0, {"discontinued": 2}) == (counts["rows"], counts["drafts"] + 2, counts["failing_rows"],
                                                counts["exceptions_by_reason"])


def test_off_refuses_a_sheet_that_does_not_follow_the_template():
    with scripted() as (client, gateway):
        set_rung(client, "off")
        r = create_run(client, seed.MESSY_SHEET)
    assert 409 == r.status_code
    assert (["cost", "product_type", "sku", "title"], ["Clr/Size", "Desc", "MAP", "Notes", "Pk", "Style", "Whsl"]) == \
        (r.json()["detail"]["missing"], r.json()["detail"]["unknown"])
    assert ({}, []) == (import_store.runs, gateway.calls)


def test_off_needs_the_merchants_default_rule():
    with scripted() as (client, _):
        set_rung(client, "off", tenant="no-prefs")
        r = create_run(client, seed.TEMPLATE_SHEET, tenant="no-prefs")
    assert (409, "the off rung needs the merchant's default pricing rule") == (r.status_code, r.json()["detail"])


def test_off_fails_a_template_sheet_that_does_not_validate():
    sheet = "sku,title,product_type,cost\nLK-100-BLACK-M,Clash,jacket,10.00\n"
    with scripted() as (client, _):
        set_rung(client, "off")
        run = create_run(client, sheet).json()
    assert ("FAILED", "exit_check_failed") == (run["status"], run["failure_reason"])
    assert not any(p.locked for p in drafts_of(run["id"]))


def test_off_cannot_be_sent_back():
    with scripted() as (client, _):
        set_rung(client, "off")
        run = create_run(client, seed.TEMPLATE_SHEET).json()
        assert 409 == act(client, run["id"], "send-back", body={"comment": "x"}).status_code


# --- saved mapping -----------------------------------------------------------------------

def test_a_saved_mapping_imports_a_readable_sheet_with_no_model():
    """Quickstart A7, SC-006, US5-2."""
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted() as (client, gateway):
        set_rung(client, "saved_mapping")
        run = create_run(client, NEXT_SEASON).json()
    assert ("READY_FOR_REVIEW", [], None) == (run["status"], gateway.calls, run["agent_release_id"])
    assert "{Style}-{colour}-{size}" == run["summary"]["mapping"]["sku_template"]


def test_only_unreadable_rows_go_to_the_agent():
    """US5-3."""
    broken = NEXT_SEASON.replace("LK-310,Ridgeline Down Jacket,Black / S,$62.00", "LK-310,Ridgeline Down Jacket,Black / S,??") \
        .replace("LK-700,Merino Liner Gloves,Grey / OS,$54.00,,12", "LK-700,Merino Liner Gloves,Grey / OS,$54.00,,dozen")
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted(turn(call("mark_exception", row_ids=["r1", "r18"], reason_code="unreadable")),
                  turn(call("finish"))) as (client, gateway):
        set_rung(client, "saved_mapping")
        run = create_run(client, broken).json()
    first_message = gateway.calls[0][0].content
    assert "Only these rows need you: r1, r18." in first_message
    assert "READY_FOR_REVIEW" == run["status"]


def test_a_saved_mapping_that_does_not_fit_the_sheet_falls_back_to_the_agent():
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted(turn(call("ask_merchant", question="New layout?"))) as (client, gateway):
        set_rung(client, "saved_mapping")
        run = create_run(client, seed.CLEAN_SHEET).json()
    assert ("AWAITING_ANSWER", 1) == (run["status"], len(gateway.calls))
    assert "approved mapping" not in gateway.calls[0][0].content


def test_without_an_approved_mapping_saved_mapping_behaves_as_act_with_approval():
    with scripted(*messy_script()) as (client, gateway):
        set_rung(client, "saved_mapping")
        run = create_run(client, seed.MESSY_SHEET).json()
    assert ("READY_FOR_REVIEW", 4) == (run["status"], len(gateway.calls))


def test_another_tenants_approved_mapping_is_not_used():
    """SC-004."""
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    seed.seed_demo("other")
    with scripted(turn(call("ask_merchant", question="How is this sheet laid out?"))) as (client, gateway):
        set_rung(client, "saved_mapping", tenant="other")
        run = create_run(client, NEXT_SEASON, tenant="other").json()
    assert ("AWAITING_ANSWER", 1) == (run["status"], len(gateway.calls))


# --- act and notify ------------------------------------------------------------------------

def test_act_and_notify_publishes_a_clean_run_and_notifies():
    """US5-5, FR-034."""
    clean_next = NEXT_SEASON.replace(",disc.", ",").replace("DISC. - clearance", "")
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted() as (client, gateway):
        set_rung(client, "act_and_notify")
        run = create_run(client, clean_next).json()
        transitions = [e["data"]["to"] for e in get(client, run["id"], suffix="/trajectory").json()["entries"]
                       if e["kind"] == "transition"]
    assert "PUBLISHED" == run["status"]
    assert len(run["publish_outcome"]["went_live"]) == run["notification"]["published_count"] > 0
    assert ["WORKING", "READY_FOR_REVIEW", "PUBLISHING", "PUBLISHED"] == transitions
    assert all(ProductStatus.ACTIVE == catalog_store.products[x["product_id"]].status
               for x in run["publish_outcome"]["went_live"])


def test_act_and_notify_stops_for_review_with_exceptions_or_no_approved_mapping():
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted() as (client, _):
        set_rung(client, "act_and_notify")
        with_exceptions = create_run(client, NEXT_SEASON).json()
    reset_import_stores()
    seed.seed_demo()
    with scripted(*messy_script()) as (client, _):
        set_rung(client, "act_and_notify")
        no_mapping = create_run(client, seed.MESSY_SHEET).json()
    assert ("READY_FOR_REVIEW", None) == (with_exceptions["status"], with_exceptions["notification"])
    assert ("READY_FOR_REVIEW", None) == (no_mapping["status"], no_mapping["notification"])


def test_act_and_notify_stops_for_review_when_the_agent_overrode_a_row():
    clean_next = NEXT_SEASON.replace(",disc.", ",").replace("DISC. - clearance", "") \
        .replace("LK-310,Ridgeline Down Jacket,Black / S,$62.00", "LK-310,Ridgeline Down Jacket,Black / S,??")
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted(turn(call("override_row", row_id="r1", field="cost", value="62.00", reason="blank in sheet")),
                  turn(call("finish"))) as (client, _):
        set_rung(client, "act_and_notify")
        run = create_run(client, clean_next).json()
    assert ("READY_FOR_REVIEW", None) == (run["status"], run["notification"])


# --- recommend ------------------------------------------------------------------------------

def test_recommend_writes_no_drafts_until_publish():
    """FR-033."""
    with scripted(*messy_script()) as (client, _):
        set_rung(client, "recommend")
        run = create_run(client, seed.MESSY_SHEET).json()
        before = drafts_of(run["id"])
        published = act(client, run["id"], "publish", body={"batch_hash": run["reviewed_hash"]}).json()
    assert ([], 5, "PUBLISHED") == (before, len(run["summary"]["preview"]), published["status"])
    assert 8 == len(published["publish_outcome"]["went_live"])


def test_a_saved_mapping_rung_run_keeps_its_approved_mapping_flag_off_after_the_agent_remaps():
    with scripted(*messy_script()) as (client, _):
        approve_messy_mapping(client)
    with scripted(turn(call("set_mapping", **MESSY_MAPPING)),
                  turn(call("override_row", row_id="r1", field="cost", value="62.00", reason="blank in sheet")),
                  turn(call("finish"))) as (client, _):
        set_rung(client, "act_and_notify")
        broken = NEXT_SEASON.replace("LK-310,Ridgeline Down Jacket,Black / S,$62.00", "LK-310,Ridgeline Down Jacket,Black / S,??")
        run = create_run(client, broken).json()
    assert ("READY_FOR_REVIEW", False) == (run["status"], import_store.runs[run["id"]].approved_mapping_used)
