"""Import runs end to end over HTTP with a scripted agent (spec 007 US2, US3, US4, US6).

Contract conformance is proven by schema fuzzing in test_import_runs_contract.py;
these cover behaviour.
"""

import itertools
from decimal import Decimal

import pytest

import app.catalog.store as catalog_store
import app.catalog.validation as validation_module
from app.catalog.models import ProductStatus
from app.import_agent.gateway import turn
from app.imports import pricing, seed
from app.imports.models import PriceEntry, PricingIn
from app.tests.catalog_helpers import catalog
import app.catalog.service as catalog_service
import app.imports.sandbox as sandbox_module
from app.tests.import_helpers import (MESSY_MAPPING, MESSY_RULE, TENANT, act, call, clean_script, create_run, get,
                                      messy_script, reset_import_stores, scripted)


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def drafts_of(run_id):
    return [p for p in catalog_store.products.values() if p.batch_id == run_id]


def variant(run_id, sku):
    return next(v for p in drafts_of(run_id) for v in p.variants if v.sku == sku)


def accounted(counts):
    return counts["drafts"] + counts["merges"] + sum(counts["exceptions_by_reason"].values())


# --- US2: import to review ---------------------------------------------------------

def test_the_map_case_reaches_review_with_every_price_from_the_rule():
    """Quickstart A1, US2-1, SC-001, SC-002."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    assert ("READY_FOR_REVIEW", True) == (run["status"], run["last_exit_check"]["passed"])
    counts = run["summary"]["counts"]
    assert (24, 24, 0) == (counts["rows"], accounted(counts), counts["failing_rows"])
    rule = PricingIn(**MESSY_RULE)
    below_map = 0
    for product in drafts_of(run["id"]):
        for v in product.variants:
            assert pricing.price_for(v.cost, product.product_type, rule) == v.price
            if product.product_type == "jacket" and v.compare_at is not None:
                below_map += v.price < v.compare_at
    with_map = [v for p in drafts_of(run["id"]) for v in p.variants if v.compare_at is not None]
    assert 11 == len(with_map) == below_map
    assert Decimal("159.99") == variant(run["id"], "LK-210-BLACK-S").compare_at


def test_the_clean_sheet_reaches_review_with_every_row_accounted():
    """SC-001."""
    with scripted(*clean_script()) as (client, _):
        run = create_run(client, seed.CLEAN_SHEET, supplier="Northwind Supply").json()
    counts = run["summary"]["counts"]
    assert ("READY_FOR_REVIEW", 15, 15, 0) == (run["status"], counts["rows"], accounted(counts), counts["failing_rows"])
    assert {"jacket", "gloves", "hat", "bag"} == {p.product_type for p in drafts_of(run["id"])}


def test_gloves_priced_per_pack_use_unit_cost_and_their_own_markup():
    """US2-2."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    glove = variant(run["id"], "LK-500-GREY-OS")
    assert (Decimal("4.50"), Decimal("11.99")) == (glove.cost, glove.price)


def test_a_type_without_pricing_blocks_finish():
    """US2-3."""
    no_hats = {**MESSY_RULE, "by_type": {k: v for k, v in MESSY_RULE["by_type"].items() if k != "hat"}}
    script = messy_script()
    script[1] = turn(call("set_mapping", **MESSY_MAPPING), call("set_pricing", **no_hats))
    with scripted(*script, turn(call("ask_merchant", question="How do you price hats?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    problems = {p["code"]: p["row_ids"] for p in run["last_exit_check"]["problems"]}
    assert ["r21", "r22"] == problems["no_pricing_for_type"]
    assert "AWAITING_ANSWER" == run["status"]


def test_discontinued_rows_are_exceptions_in_the_summary():
    """US2-4, SC-010."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    assert [{"row_id": r, "reason_code": "discontinued", "note": "marked in the sheet"} for r in ("r15", "r16", "r17")] == \
        run["summary"]["exceptions"]
    assert not any(v.sku.startswith(("LK-250", "LK-260")) for p in drafts_of(run["id"]) for v in p.variants)


def test_rows_for_an_existing_product_are_merges_not_drafts():
    """US2-5."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    assert 2 == run["summary"]["counts"]["merges"]
    assert not any(p.title == "Ridge Shell" for p in drafts_of(run["id"]))


def test_the_summary_shows_mapping_rule_assumptions_samples_and_hash():
    """US2-8."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
    s = run["summary"]
    assert ("{Style}-{colour}-{size}", False) == (s["mapping"]["sku_template"], s["rule"]["respect_map"])
    assert 3 == len(s["assumptions"])
    assert {"most_expensive", "least_expensive", "largest_compare_at_gap"} == set(s["samples"])
    assert (s["batch_hash"], 64) == (run["reviewed_hash"], len(s["batch_hash"]))


@pytest.mark.parametrize("state", ["WORKING", "AWAITING_ANSWER", "READY_FOR_REVIEW"])
def test_drafts_are_invisible_before_publishing(state):
    """US2-9, SC-003."""
    script = messy_script()
    if state == "AWAITING_ANSWER":
        script = script[:2] + [turn(call("ask_merchant", question="?"))]
    elif state == "WORKING":
        script = script[:2] + [turn(call("profile_sheet"))]
    with scripted(*script, turn_budget=3) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        visible = catalog(client, "GET", "/products", tenant=TENANT, params={"text": "Ridgeline"}).json()
    assert [] == visible
    assert drafts_of(run["id"]) and all(ProductStatus.DRAFT == p.status for p in drafts_of(run["id"]))


# --- C1: the same validation for manual and imported drafts (SC-008, quickstart A6) ----------

PARITY = {
    "compare_at_not_above_price": "sku,title,product_type,cost,compare_at\nPX-1,Parity Jacket,jacket,50.00,100.00\n",
    "duplicate_sku": "sku,title,product_type,cost\nLK-100-BLACK-M,Parity Jacket,jacket,50.00\n",
    "inconsistent_options": ("sku,title,product_type,option1,option2,cost\n"
                             "PX-1,Parity Jacket,jacket,colour=Black,size=M,50.00\nPX-2,Parity Jacket,jacket,size=L,,50.00\n"),
    "duplicate_options": ("sku,title,product_type,option1,cost\n"
                          "PX-1,Parity Jacket,jacket,size=M,50.00\nPX-2,Parity Jacket,jacket,size=M,50.00\n"),
}


def imported_draft(sheet):
    header = sheet.splitlines()[0].split(",")
    script = [turn(call("set_mapping", sku_column="sku", title_column="title", cost_column="cost",
                        option_columns=[c for c in ("option1", "option2") if c in header],
                        compare_at_column="compare_at" if "compare_at" in header else None,
                        product_type={"column": "product_type"}, group_by="title"),
                   call("set_pricing", by_type={"jacket": {"markup": 2.2, "rounding": "end_99"}})),
              turn(call("ask_merchant", question="stop here"))]
    with scripted(*script) as (client, _):
        run = create_run(client, sheet).json()
    [draft] = drafts_of(run["id"])
    return draft


@pytest.mark.parametrize("rule", sorted(PARITY))
def test_manual_and_imported_drafts_get_the_same_problems(rule, monkeypatch):
    """SC-008, quickstart A6: one validator, the same answer on both paths."""
    calls = []
    real = validation_module.validate

    def spy(product, *args, **kwargs):
        calls.append(product.id)
        return real(product, *args, **kwargs)

    monkeypatch.setattr(sandbox_module, "validate", spy)
    monkeypatch.setattr(catalog_service, "validate", spy)

    imported = imported_draft(PARITY[rule])
    body = {"supplier": seed.LARKSPUR, "title": imported.title, "product_type": imported.product_type,
            "variants": [v.model_dump(mode="json") for v in imported.variants]}
    with scripted() as (client, _):
        manual = catalog(client, "POST", "/products", tenant=TENANT, body=body).json()
        manual_report = catalog(client, "POST", f"/products/{manual['id']}/validate", tenant=TENANT).json()
    imported_report = real(imported, TENANT, drafts_of(imported.batch_id))

    def as_tuples(problems):
        return sorted((p["rule"], p["sku"], str(p["values"])) for p in problems)

    assert as_tuples(manual_report["problems"]) == as_tuples([p.model_dump(mode="json") for p in imported_report])
    assert rule in {p["rule"] for p in manual_report["problems"]}
    assert imported.id in calls and manual["id"] in calls


def test_a_blank_title_is_refused_on_both_paths():
    """missing_field: the import path refuses it as unreadable before a draft exists;
    the manual path's validation names it. Neither publishes it."""
    with scripted(turn(call("set_mapping", sku_column="sku", title_column="title", cost_column="cost",
                            product_type={"column": "product_type"}),
                       call("set_pricing", by_type={"jacket": {"markup": 2.2, "rounding": "end_99"}})),
                  turn(call("ask_merchant", question="stop"))) as (client, _):
        run = create_run(client, "sku,title,product_type,cost\nPX-1, ,jacket,50.00\n").json()
        manual = catalog(client, "POST", "/products", tenant=TENANT, body={
            "supplier": "S", "title": " ", "product_type": "jacket",
            "variants": [{"sku": "PX-1", "cost": 50.0, "price": 110.99}]}).json()
        report = catalog(client, "POST", f"/products/{manual['id']}/validate", tenant=TENANT).json()
    assert [] == drafts_of(run["id"])
    assert 1 == run["summary"]["counts"]["failing_rows"]
    assert ["missing_field"] == [p["rule"] for p in report["problems"]]


def test_an_import_can_never_price_at_or_below_cost():
    """price_not_above_cost cannot come from the import path (research R9)."""
    costs = [Decimal(c) / 100 for c in itertools.chain(range(1, 300), range(300, 100_000_00, 99_991))]
    packs = [(Decimal("1.02"), 12), (Decimal("0.13"), 3), (Decimal("999.99"), 7)]
    markups = [Decimal(m) for m in ("1.01", "1.1", "2.2", "5")]
    for rounding in ("cents", "end_99", "end_95", "whole"):
        for markup in markups:
            rule = PricingIn(by_type={"x": PriceEntry(markup=markup, rounding=rounding)})
            for cost in costs + [pricing.unit_cost(c, "pack", n) for c, n in packs]:
                unit = pricing.unit_cost(cost, "unit", None)
                assert pricing.price_for(unit, "x", rule) > unit, (cost, markup, rounding)


# --- US3: publish, send back, discard ----------------------------------------------------

def test_send_back_resumes_working_with_the_comment_and_a_new_hash():
    """Quickstart A5, US3-5."""
    higher = {**MESSY_RULE, "by_type": {**MESSY_RULE["by_type"], "jacket": {"markup": 2.3, "rounding": "end_99"}}}
    with scripted(*messy_script(), turn(call("set_pricing", **higher)), turn(call("finish"))) as (client, gateway):
        run = create_run(client, seed.MESSY_SHEET).json()
        old_hash = run["reviewed_hash"]
        back = act(client, run["id"], "send-back", body={"comment": "Use 2.3x for jackets."}).json()
        stale = act(client, run["id"], "publish", body={"batch_hash": old_hash})
    assert "READY_FOR_REVIEW" == back["status"]
    assert back["reviewed_hash"] not in (None, old_hash)
    assert "The merchant sent the batch back: Use 2.3x for jackets." == gateway.calls[4][-1].content
    assert 409 == stale.status_code
    assert Decimal("142.99") == variant(run["id"], "LK-210-BLACK-S").price


def test_discard_from_review_removes_drafts_and_keeps_the_trajectory():
    """US3-6."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        discarded = act(client, run["id"], "discard").json()
        trajectory = get(client, run["id"], suffix="/trajectory").json()
    assert ("DISCARDED", []) == (discarded["status"], drafts_of(run["id"]))
    assert "DISCARDED" == trajectory["entries"][-1]["data"]["to"]


@pytest.mark.parametrize("action,body", [("publish", {"batch_hash": "0" * 64}), ("send-back", {"comment": "x"}),
                                         ("answers", {"answer": "x"})])
def test_actions_in_the_wrong_status_are_refused(action, body):
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        act(client, run["id"], "discard")
        refused = act(client, run["id"], action, body=body)
        after = get(client, run["id"]).json()
    assert (409, "DISCARDED") == (refused.status_code, after["status"])


# --- US4: questions ------------------------------------------------------------------

def test_a_question_pauses_the_run_and_an_answer_resumes_it():
    """US4-1, US4-2."""
    ask = turn(call("ask_merchant", question="Is Whsl the price of a pack?"))
    with scripted(messy_script()[0], ask, *messy_script()[1:]) as (client, gateway):
        paused = create_run(client, seed.MESSY_SHEET).json()
        resumed = act(client, paused["id"], "answers", body={"answer": "Yes, a pack of Pk units."}).json()
    assert ("AWAITING_ANSWER", "Is Whsl the price of a pack?") == (paused["status"], paused["pending_question"])
    assert ("READY_FOR_REVIEW", None) == (resumed["status"], resumed["pending_question"])
    assert "The merchant answered: Yes, a pack of Pk units." == gateway.calls[2][-1].content


def test_an_answer_when_no_question_is_pending_is_refused():
    """US4-3."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        assert 409 == act(client, run["id"], "answers", body={"answer": "x"}).status_code


def test_discarding_a_paused_run_cancels_it():
    with scripted(*messy_script()[:2], turn(call("ask_merchant", question="?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        cancelled = act(client, run["id"], "discard").json()
    assert ("CANCELLED", []) == (cancelled["status"], drafts_of(run["id"]))


# --- US6: the trajectory -------------------------------------------------------------

def test_the_trajectory_matches_the_script_and_the_hashes_match():
    """US6-1, US6-3."""
    with scripted(*messy_script()) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        published = act(client, run["id"], "publish", body={"batch_hash": run["summary"]["batch_hash"]}).json()
        trajectory = get(client, run["id"], suffix="/trajectory").json()
    entries = trajectory["entries"]
    assert list(range(1, len(entries) + 1)) == [e["seq"] for e in entries]
    calls = [e["data"]["name"] for e in entries if e["kind"] == "tool_call"]
    assert ["profile_sheet", "pricing_profile", "set_mapping", "set_pricing", "merge_into", "merge_into", "finish"] == calls
    assert 4 == sum(e["kind"] == "model_turn" for e in entries)
    assert 1 == sum(e["kind"] == "mapping_version" for e in entries) == sum(e["kind"] == "rule_version" for e in entries)
    transitions = [e["data"]["to"] for e in entries if e["kind"] == "transition"]
    assert ["WORKING", "READY_FOR_REVIEW", "PUBLISHING", "PUBLISHED"] == transitions
    assert published["reviewed_hash"] == published["published_hash"]
    assert run["agent_release_id"] == trajectory["agent_release"]["release_id"]


def test_a_rejected_call_and_its_error_are_both_recorded():
    """US6-2."""
    with scripted(turn(call("search_catalog", tenant_id="other")), turn(call("ask_merchant", question="?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        entries = get(client, run["id"], suffix="/trajectory").json()["entries"]
    rejected = next(e for e in entries if e["kind"] == "tool_call")
    result = next(e for e in entries if e["kind"] == "tool_result")
    assert (False, "invalid_arguments") == (rejected["data"]["valid"], result["data"]["result"]["error"])


def test_the_release_id_is_stable_across_runs():
    with scripted(*messy_script(), *messy_script()) as (client, _):
        first = create_run(client, seed.MESSY_SHEET).json()["agent_release_id"]
        reset_import_stores()
        seed.seed_demo()
        second = create_run(client, seed.MESSY_SHEET).json()["agent_release_id"]
    assert first == second and len(first) == 12
