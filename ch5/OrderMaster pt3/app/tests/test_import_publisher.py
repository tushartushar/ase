"""Publishing the reviewed batch (spec 007 FR-025 to FR-027, FR-035, FR-038, research R10, R11)."""

from decimal import Decimal

import pytest

import app.catalog.store as catalog_store
import app.imports.store as import_store
from app.catalog import service as catalog_service
from app.catalog.models import ProductIn, ProductStatus
from app.imports import seed
from app.tests.catalog_helpers import catalog
from app.tests.import_helpers import (TENANT, act, call, clean_script, create_run, messy_script, reset_import_stores,
                                      ridge_shell_id, scripted)
from app.import_agent.gateway import turn


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def reviewed(client, sheet=seed.MESSY_SHEET, supplier=seed.LARKSPUR):
    return create_run(client, sheet, supplier=supplier).json()


def publish(client, run, batch_hash=None):
    return act(client, run["id"], "publish", body={"batch_hash": batch_hash or run["reviewed_hash"]})


def test_a_stale_hash_publishes_nothing():
    """Quickstart A4, SC-005."""
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        refused = publish(client, run, "0" * 64)
    assert 409 == refused.status_code
    assert all(ProductStatus.DRAFT == p.status for p in catalog_store.products.values() if p.batch_id == run["id"])
    assert "READY_FOR_REVIEW" == import_store.runs[run["id"]].status.value


def test_publishing_makes_the_batch_active_and_records_both_hashes():
    """US3-1, FR-006, FR-038."""
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        published = publish(client, run).json()
    assert "PUBLISHED" == published["status"]
    live = [catalog_store.products[x["product_id"]] for x in published["publish_outcome"]["went_live"]]
    assert 8 == len(live)
    assert all((ProductStatus.ACTIVE, f"import:{run['id']}", None) == (p.status, p.created_by, p.batch_id) for p in live)
    assert published["reviewed_hash"] == published["published_hash"] == run["reviewed_hash"]
    approved = import_store.approved_mappings[(TENANT, "larkspur outdoor")]
    assert (run["id"], "{Style}-{colour}-{size}") == (approved.from_run_id, approved.mapping.sku_template)


def test_merges_add_variants_and_refresh_costs():
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        published = publish(client, run).json()
    shell = catalog_store.products[ridge_shell_id()]
    by_sku = {v.sku: v for v in shell.variants}
    assert (Decimal("41.00"), Decimal("90.99")) == (by_sku["LK-100-BLACK-M"].cost, by_sku["LK-100-BLACK-M"].price)
    assert Decimal("90.99") == by_sku["LK-100-BLACK-XL"].price
    assert 2 == published["publish_outcome"]["merges_applied"]


def test_a_draft_changed_while_in_review_is_not_published():
    """Research R10: the hash is recomputed from the stored drafts at publish."""
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        draft = next(p for p in catalog_store.products.values() if p.batch_id == run["id"])
        draft.title = "Tampered"
        refused = publish(client, run)
    assert 409 == refused.status_code
    assert import_store.runs[run["id"]].published_hash is None


def test_publishing_twice_publishes_nothing_more():
    """US3-4."""
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        first = publish(client, run).json()
        active = sum(ProductStatus.ACTIVE == p.status for p in catalog_store.products.values())
        second = publish(client, run)
    assert (200, first["publish_outcome"]) == (second.status_code, second.json()["publish_outcome"])
    assert active == sum(ProductStatus.ACTIVE == p.status for p in catalog_store.products.values())


def test_two_runs_drafting_the_same_sku_end_partially_published():
    """Quickstart A9, US3-3, FR-027."""
    with scripted(*clean_script(), *clean_script()) as (client, _):
        first = reviewed(client, sheet=seed.CLEAN_SHEET, supplier="Northwind Supply")
        second = reviewed(client, sheet=seed.CLEAN_SHEET, supplier="Northwind Supply")
        assert "PUBLISHED" == publish(client, first).json()["status"]
        partial = publish(client, second).json()
        refused_id = next(p.id for p in catalog_store.products.values() if p.batch_id == second["id"])
        fixable = catalog(client, "PUT", f"/products/{refused_id}", tenant=TENANT, body={
            "supplier": "Northwind Supply", "title": "Cirrus Jacket", "product_type": "jacket",
            "variants": [{"sku": "NEW-1", "cost": 46.0, "price": 101.99}]})
    assert "PARTIALLY_PUBLISHED" == partial["status"]
    assert [] == partial["publish_outcome"]["went_live"]
    assert {"duplicate_sku"} == {x["reason"] for x in partial["publish_outcome"]["not_published"]}
    assert 200 == fixable.status_code  # unpublished drafts stay DRAFT and can be fixed by hand


def test_a_merge_that_no_longer_fits_is_not_published():
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        shell = catalog_store.products[ridge_shell_id()]
        shell.variants[0].sku = "RENAMED"
        partial = publish(client, run).json()
    reasons = [x["reason"] for x in partial["publish_outcome"]["not_published"]]
    assert ["no variant with sku LK-100-BLACK-M"] == reasons
    assert "PARTIALLY_PUBLISHED" == partial["status"]


def test_a_merge_that_would_break_validation_is_not_published():
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        shell = catalog_store.products[ridge_shell_id()]
        shell.variants.append(shell.variants[0].model_copy(update={"sku": "LK-100-BLACK-XL"}))
        partial = publish(client, run).json()
    # The pasted copy repeats the M variant's options, so both merges into the product now fail validation.
    assert [(["r23"], "duplicate_options"), (["r24"], "duplicate_options, duplicate_sku")] == \
        [(x["row_ids"], x["reason"]) for x in partial["publish_outcome"]["not_published"]]


def test_a_merge_target_that_is_no_longer_active_is_reported():
    with scripted(*messy_script()) as (client, _):
        run = reviewed(client)
        shell = catalog_store.products.pop(ridge_shell_id())
        replacement = catalog_service.new_product(TENANT, ProductIn(
            supplier=shell.supplier, title=shell.title, product_type=shell.product_type,
            variants=[v.model_dump() for v in shell.variants]), created_by="manual", product_id=shell.id)
        catalog_service.store_drafts([replacement])
        partial = publish(client, run).json()
    assert {"product_not_active"} == {x["reason"] for x in partial["publish_outcome"]["not_published"]}


def test_publish_on_a_run_that_is_not_in_review_is_refused():
    with scripted(*messy_script()[:2], turn(call("ask_merchant", question="?"))) as (client, _):
        run = create_run(client, seed.MESSY_SHEET).json()
        assert 409 == publish(client, run, "0" * 64).status_code
