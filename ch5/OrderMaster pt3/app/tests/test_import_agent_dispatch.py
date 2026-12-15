"""Tool dispatch and the host tools (spec 007 FR-009 to FR-015, research R4).

dispatch() never raises; every call, valid or not, is in the trajectory.
"""

import json
from decimal import Decimal

import pytest

import app.catalog.store as catalog_store
import app.import_agent.dispatch as dispatch_module
from app.catalog import service as catalog
from app.catalog.models import ProductIn
from app.import_agent.dispatch import dispatch, tool_schema_sha256, tool_schemas
from app.imports import seed, tools
from app.tests.catalog_helpers import product_in
from app.tests.import_helpers import (MESSY_MAPPING, MESSY_RULE, call, ctx_of, make_run, reset_import_stores,
                                      ridge_shell_id)


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


@pytest.fixture
def run():
    return make_run(seed.MESSY_SHEET)


def do(run, name, **arguments):
    return dispatch(ctx_of(run), call(name, **arguments))


def test_an_unknown_tool_is_an_error_result(run):
    assert "unknown_tool" == do(run, "publish_everything")["error"]
    assert ("tool_call", False, "unknown_tool") == (run.trajectory[-2].kind, run.trajectory[-2].data["valid"],
                                                     run.trajectory[-2].data["error"])
    assert "tool_result" == run.trajectory[-1].kind


def test_a_call_naming_a_tenant_is_rejected_and_recorded(run):
    """Quickstart A3, SC-004: the tenant only ever comes from the run."""
    result = do(run, "search_catalog", text="Shell", tenant_id="other-tenant")
    assert "invalid_arguments" == result["error"]
    assert ["tenant_id"] == result["details"][0]["loc"]
    recorded = run.trajectory[-2].data
    assert (False, "other-tenant") == (recorded["valid"], recorded["arguments"]["tenant_id"])


def test_bad_arguments_are_an_error_result(run):
    assert "invalid_arguments" == do(run, "read_rows", start=0, count=500)["error"]


def test_an_override_cannot_set_a_price(run):
    result = do(run, "override_row", row_id="r1", field="price", value="1.00", reason="supplier note says so")
    assert "invalid_arguments" == result["error"]


def test_a_host_refusal_and_a_host_bug_are_error_results(run, monkeypatch):
    assert {"error": "tool_failed", "detail": "unknown row ids: r99"} == \
        do(run, "mark_exception", row_ids=["r99"], reason_code="unreadable")
    broken = {**tools.TOOLS, "profile_sheet": ("x", tools.NoArgs, lambda ctx, args: 1 / 0)}
    monkeypatch.setattr(dispatch_module, "TOOLS", broken)
    assert {"error": "tool_failed", "detail": "ZeroDivisionError"} == do(run, "profile_sheet")


def test_tool_schemas_refuse_unknown_fields_and_are_sorted():
    schemas = tool_schemas()
    assert sorted(s["name"] for s in schemas) == [s["name"] for s in schemas]
    mapping = next(s for s in schemas if s["name"] == "set_mapping")["input_schema"]
    assert mapping["additionalProperties"] is False
    assert all(d.get("additionalProperties") is False for d in mapping["$defs"].values() if "properties" in d)
    assert 12 == len(schemas)
    assert tool_schema_sha256() == tool_schema_sha256()


def test_read_tools(run):
    assert 24 == do(run, "profile_sheet")["rows"]
    assert ["r2", "r3"] == [r["row_id"] for r in do(run, "read_rows", start=2, count=2)["rows"]]
    shells = do(run, "search_catalog", supplier="Larkspur Outdoor", supplier_skus=["LK-100"])["products"]
    assert [("Ridge Shell", ["LK-100", "LK-100"])] == [(p["title"], p["supplier_skus"]) for p in shells]
    assert 12 == len(do(run, "search_catalog", product_type="hat")["products"])


def test_pricing_profile_reports_ratios_and_endings(run):
    jackets = do(run, "pricing_profile", product_type="jacket")
    assert (48, {".99": 1.0}) == (jackets["count"], jackets["endings"])
    assert 2.17 < jackets["price_to_cost"]["median"] < 2.23
    assert {"product_type": "kayak", "count": 0} == do(run, "pricing_profile", product_type="kayak")


def test_pricing_profile_with_one_variant_and_unusual_endings(run):
    bags = [p for p in catalog_store.products.values() if p.product_type == "bag"]
    for p in bags[1:]:
        del catalog_store.products[p.id]
    bags[0].variants[0].price = Decimal("50.12")
    single = do(run, "pricing_profile", product_type="bag")
    assert (1, {"other": 1.0}) == (single["count"], single["endings"])
    assert single["price_to_cost"]["q1"] == single["price_to_cost"]["q3"]


def test_merchant_preferences(run):
    prefs = do(run, "get_merchant_preferences")["preferences"]
    assert {"jacket": 2.2, "gloves": 2.5, "hat": 2.0, "bag": 1.8} == prefs["markup_by_type"]
    other = make_run(seed.MESSY_SHEET, tenant="no-prefs")
    assert {"preferences": None} == do(other, "get_merchant_preferences")


def test_write_tools_return_a_compact_sandbox_summary(run):
    """FR-012: counts, row ids and codes only, never sheet text; small."""
    do(run, "set_mapping", **MESSY_MAPPING)
    result = do(run, "set_pricing", **MESSY_RULE)
    assert {"rows", "parsed", "drafts", "merges", "exceptions", "overrides", "unaccounted", "failing",
            "failing_count"} == set(result)
    text = json.dumps(result)
    assert len(text) < 4096
    assert "Ridge" not in text and "$" not in text
    assert ["r23"] == [f["row_id"] for f in result["failing"]]
    assert ["mapping_version", "rule_version"] == [e.kind for e in run.trajectory if e.kind.endswith("version")]


def test_a_mapping_the_sheet_cannot_satisfy_is_refused(run):
    result = do(run, "set_mapping", **{**MESSY_MAPPING, "title_column": "Description"})
    assert ("tool_failed", "no column named 'Description'") == (result["error"], result["detail"])
    assert [] == run.mapping_versions


def test_override_and_exception_tools(run):
    do(run, "set_mapping", **MESSY_MAPPING)
    do(run, "set_pricing", **MESSY_RULE)
    assert 1 == do(run, "override_row", row_id="r22", field="title", value="Trail Cap II", reason="new name")["overrides"]
    assert {"error": "tool_failed", "detail": "unknown row ids: r0"} == \
        do(run, "override_row", row_id="r0", field="title", value="x", reason="y")
    result = do(run, "mark_exception", row_ids=["r21", "r22"], reason_code="out_of_scope", note="hats later")
    assert 5 == result["exceptions"]  # three discontinued rows plus these two


def test_merge_into_needs_an_active_product_of_the_same_supplier(run):
    assert 1 == do(run, "merge_into", row_ids=["r23"], product_id=ridge_shell_id(), kind="cost_refresh")["merges"]
    assert "no product nope" == do(run, "merge_into", row_ids=["r24"], product_id="nope", kind="new_variants")["detail"]
    other_supplier = next(p.id for p in catalog_store.products.values() if p.supplier != seed.LARKSPUR)
    assert "same supplier" in do(run, "merge_into", row_ids=["r24"], product_id=other_supplier, kind="new_variants")["detail"]
    draft = catalog.create_draft(seed.DEMO, ProductIn(**product_in(supplier=seed.LARKSPUR)))
    assert "ACTIVE" in do(run, "merge_into", row_ids=["r24"], product_id=draft.id, kind="new_variants")["detail"]


def test_ask_merchant_and_finish(run):
    assert {"paused": True, "detail": "the run waits for the merchant's answer"} == do(run, "ask_merchant", question="Per pack?")
    assert "Per pack?" == run.pending_question
    result = do(run, "finish")
    assert False is result["passed"]
    assert {"no_mapping", "no_rule", "question_pending"} == {p["code"] for p in result["problems"]}
