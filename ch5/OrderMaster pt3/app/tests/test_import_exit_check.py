"""The host's exit check, one test per problem code (spec 007 FR-019, FR-020, FR-033)."""

import pytest

import app.catalog.store as catalog_store
from app.catalog import service as catalog_service
from app.catalog.models import ProductIn
from app.imports import seed
from app.imports.exit_check import check
from app.imports.models import Merge, Override, RowException
from app.imports.sandbox import compute, rebuild
from app.tests.import_helpers import MESSY_MAPPING, MESSY_RULE, make_run, reset_import_stores, ridge_shell_id


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def messy_run(rung="act_with_approval", **mapping_changes):
    run = make_run(seed.MESSY_SHEET, rung=rung, mapping={**MESSY_MAPPING, **mapping_changes}, rule=MESSY_RULE)
    run.merges += [Merge(row_ids=["r23"], product_id=ridge_shell_id(), kind="cost_refresh"),
                   Merge(row_ids=["r24"], product_id=ridge_shell_id(), kind="new_variants")]
    rebuild(run)
    return run


def codes(result):
    return {p.code: p.row_ids for p in result.problems}


def test_a_complete_batch_passes_and_is_recorded():
    run = messy_run()
    result = check(run)
    assert (True, []) == (result.passed, result.problems)
    assert result == run.last_exit_check
    assert {"passed": True, "problems": []} == run.trajectory[-1].data


def test_no_mapping_and_no_rule():
    run = make_run(seed.MESSY_SHEET)
    assert {"no_mapping": [], "no_rule": []} == codes(check(run))


def test_unaccounted_rows_are_listed():
    run = messy_run()
    run.merges.clear()
    rebuild(run)
    assert ["r23"] == codes(check(run))["draft_invalid"]  # its SKU is ACTIVE; unmerged, it collides
    run.overrides.append(Override(row_id="r23", field="cost", value="lots", reason="test"))
    rebuild(run)
    assert ["r23"] == codes(check(run))["unaccounted_rows"]


def test_a_row_drafted_and_excepted_is_accounted_twice():
    run = messy_run()
    run.exceptions.append(RowException(row_id="r24", reason_code="out_of_scope"))
    assert ["r24"] == codes(check(run))["rows_accounted_twice"]


def test_a_type_without_pricing_is_named():
    run = messy_run()
    run.rule_versions[-1] = run.rule.model_copy(update={"by_type": {k: v for k, v in run.rule.by_type.items() if k != "hat"}})
    result = codes(check(run))
    assert ["r21", "r22"] == result["no_pricing_for_type"]
    assert "unaccounted_rows" not in result
    assert "hat" in next(p.detail for p in check(run).problems if p.code == "no_pricing_for_type")


def test_a_merge_of_an_unreadable_row_is_invalid():
    run = messy_run()
    run.overrides.append(Override(row_id="r24", field="cost", value="lots", reason="test"))
    assert ["r24"] == codes(check(run))["merge_invalid"]


def test_a_stored_draft_whose_price_differs_from_the_rule_is_a_mismatch():
    run = messy_run()
    draft = next(p for p in catalog_store.products.values() if p.batch_id == run.id and p.title == "Summit Parka")
    draft.variants[0].price = draft.variants[0].price + 1
    assert ["r10"] == codes(check(run))["price_mismatch"]


def test_a_pending_question_blocks_finish():
    run = messy_run()
    run.pending_question = "Is Whsl per pack?"
    [problem] = check(run).problems
    assert ("question_pending", "Is Whsl per pack?") == (problem.code, problem.detail)


def test_recommend_does_not_check_validation_or_prices():
    run = messy_run(rung="recommend")
    run.merges.clear()
    rebuild(run)
    assert check(run).passed  # r23 collides with an ACTIVE SKU; validation runs only at publish


def test_a_price_above_the_ceiling_is_a_row_problem():
    run = make_run("sku,title,product_type,cost\nBIG-1,Yacht Jacket,jacket,999999.00\n",
                   mapping={"sku_column": "sku", "title_column": "title", "cost_column": "cost",
                            "product_type": {"column": "product_type"}}, rule=MESSY_RULE)
    assert ["r1"] == codes(check(run))["unaccounted_rows"]
    assert ["price_out_of_range"] == compute(run).row_problems["r1"]


def test_a_discontinued_row_the_agent_already_excepted_is_not_counted_twice():
    run = messy_run()
    run.exceptions.append(RowException(row_id="r15", reason_code="merchant_excluded", note="agent saw it first"))
    result = check(run)
    assert result.passed
    assert ["merchant_excluded", "discontinued", "discontinued"] == [e.reason_code for e in compute(run).exceptions]


def merge_run(**mapping_changes):
    run = make_run(seed.MESSY_SHEET, mapping={**MESSY_MAPPING, **mapping_changes}, rule=MESSY_RULE)
    run.merges += [Merge(row_ids=["r23"], product_id=ridge_shell_id(), kind="cost_refresh"),
                   Merge(row_ids=["r24"], product_id=ridge_shell_id(), kind="new_variants")]
    rebuild(run)
    return run


def test_a_merge_with_other_option_names_fails_before_review():
    """The real-model run: options named Color/Size merged into a product using colour/size."""
    run = merge_run(variant_pattern=r"(?P<Color>[^/]+?)\s*/\s*(?P<Size>.+)", sku_template="{Style}-{Color}-{Size}")
    assert ["r24"] == codes(check(run))["merge_invalid"]
    assert ["merge_invalid:inconsistent_options"] == compute(run).row_problems["r24"]


def test_a_cost_refresh_with_no_matching_variant_fails_before_review():
    run = merge_run()
    run.overrides.append(Override(row_id="r23", field="sku", value="LK-100-NAVY-M", reason="test"))
    rebuild(run)
    assert ["r23"] == codes(check(run))["merge_invalid"]
    assert ["merge_invalid:no variant with sku LK-100-NAVY-M"] == compute(run).row_problems["r23"]


def test_a_merge_into_a_product_no_longer_active_or_gone_fails_before_review():
    run = merge_run()
    shell = catalog_store.products.pop(ridge_shell_id())
    assert ["merge_invalid:product_not_found"] == compute(run).row_problems["r24"]
    draft = catalog_service.new_product(seed.DEMO, ProductIn(supplier=shell.supplier, title=shell.title,
                                        product_type=shell.product_type, variants=[v.model_dump() for v in shell.variants]),
                                        created_by="manual", product_id=shell.id)
    catalog_service.store_drafts([draft])
    assert ["merge_invalid:product_not_active"] == compute(run).row_problems["r24"]
    assert ["r23", "r24"] == codes(check(run))["merge_invalid"]


def test_a_valid_merge_adds_no_problem():
    run = merge_run()
    assert check(run).passed
    assert [] == compute(run).row_problems.get("r24", [])
