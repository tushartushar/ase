"""Review summary and batch hash (spec 007 FR-023, FR-024, research R10)."""

from decimal import Decimal

import pytest

import app.catalog.store as catalog_store
from app.imports import seed
from app.imports.models import Merge, Override, RowException
from app.imports.sandbox import rebuild
from app.imports.summary import batch_hash, build
from app.tests.import_helpers import MESSY_MAPPING, MESSY_RULE, make_run, reset_import_stores, ridge_shell_id


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def messy_run(rung="act_with_approval"):
    run = make_run(seed.MESSY_SHEET, rung=rung, mapping=MESSY_MAPPING, rule=MESSY_RULE)
    run.merges += [Merge(row_ids=["r23"], product_id=ridge_shell_id(), kind="cost_refresh"),
                   Merge(row_ids=["r24"], product_id=ridge_shell_id(), kind="new_variants")]
    rebuild(run)
    return run


def test_the_hash_is_stable_across_rebuilds():
    run = messy_run()
    first = batch_hash(run)
    rebuild(run)
    assert first == batch_hash(run)


@pytest.mark.parametrize("change", ["mapping", "rule", "draft", "exception", "override", "merge"])
def test_the_hash_changes_when_any_input_changes(change):
    run = messy_run()
    before = batch_hash(run)
    if change == "mapping":
        run.mapping_versions.append(run.mapping.model_copy(update={"assumptions": ["changed"], "version": 2}))
    elif change == "rule":
        run.rule_versions.append(run.rule.model_copy(update={"respect_map": True, "version": 2}))
    elif change == "draft":
        draft = next(p for p in catalog_store.products.values() if p.batch_id == run.id)
        draft.title = "Renamed"
    elif change == "exception":
        run.exceptions.append(RowException(row_id="r22", reason_code="out_of_scope"))
    elif change == "override":
        run.overrides.append(Override(row_id="r22", field="title", value="Cap", reason="test"))
    else:
        run.merges.pop()
    if change in {"rule", "mapping", "exception", "override", "merge"}:
        rebuild(run)
    assert before != batch_hash(run)


def test_the_summary_is_built_from_host_records():
    run = messy_run()
    s = build(run)
    assert {"rows": 24, "drafts": 19, "merges": 2, "overrides": 0, "failing_rows": 0,
            "exceptions_by_reason": {"discontinued": 3}} == s["counts"]
    assert ["Whsl is the cost of a pack of Pk units.", "MAP is shown as the compare-at price.",
            "Jackets at 2.2x cost ending in .99, as the merchant's other jackets."] == s["assumptions"]
    assert ["r15", "r16", "r17"] == [e["row_id"] for e in s["exceptions"]]
    assert ("Summit Parka", 187.99) == (s["samples"]["most_expensive"]["title"], s["samples"]["most_expensive"]["price"])
    assert ("Merino Liner Gloves", 11.99) == (s["samples"]["least_expensive"]["title"], s["samples"]["least_expensive"]["price"])
    gap = s["samples"]["largest_compare_at_gap"]
    assert 23.0 == round(gap["compare_at"] - gap["price"], 2)
    assert batch_hash(run) == s["batch_hash"]
    assert "preview" not in s


def test_no_summary_before_a_mapping_and_empty_samples_without_drafts():
    run = make_run(seed.MESSY_SHEET)
    assert build(run) is None
    run = make_run("sku,title,cost\nA,Hat,5\n", mapping={"sku_column": "sku", "title_column": "title",
                                                         "cost_column": "cost", "product_type": {"default": "hat"}})
    s = build(run)
    assert {"most_expensive": None, "least_expensive": None, "largest_compare_at_gap": None} == s["samples"]
    assert s["rule"] is None


def test_recommend_hashes_decisions_and_previews_without_writing():
    run = messy_run(rung="recommend")
    s = build(run)
    assert 5 == len(s["preview"])
    assert ("Ridgeline Down Jacket", 136.99) == (s["preview"][0]["title"], s["preview"][0]["price"])
    assert [] == [p for p in catalog_store.products.values() if p.batch_id == run.id]
    assert Decimal("62.00") == Decimal(str(s["preview"][0]["cost"]))
