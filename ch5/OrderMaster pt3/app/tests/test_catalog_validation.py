"""FR-002/FR-003: the one set of catalog rules, each with a passing and a failing case."""

from decimal import Decimal

import pytest

from app.catalog.models import Variant
from app.catalog.validation import validate
from app.tests.catalog_helpers import TENANT, make_product, reset_catalog, seed_active


@pytest.fixture(autouse=True)
def clean():
    reset_catalog()
    yield
    reset_catalog()


def v(sku="A-1", cost="40.00", price="87.99", compare_at=None, **options):
    return Variant(sku=sku, cost=Decimal(cost), price=Decimal(price),
                   compare_at=None if compare_at is None else Decimal(compare_at), options=options)


def rules(problems):
    return [p.rule for p in problems]


def test_a_valid_product_has_no_problems():
    product = make_product(variants=[v("A-1", colour="Black"), v("A-2", colour="Red", compare_at="99.00")])
    assert [] == validate(product, TENANT)


def test_price_at_or_below_cost_is_named_with_its_values():
    product = make_product(variants=[v("A-1", cost="40.00", price="40.00")])
    [problem] = validate(product, TENANT)
    assert ("price_not_above_cost", "A-1") == (problem.rule, problem.sku)
    assert {"price": 40.0, "cost": 40.0} == problem.values
    assert product.id == problem.product_id


def test_compare_at_equal_to_price_fails():
    product = make_product(variants=[v(compare_at="87.99")])
    assert ["compare_at_not_above_price"] == rules(validate(product, TENANT))


def test_a_sku_active_in_the_same_tenant_is_a_duplicate():
    seed_active(sku="A-1")
    [problem] = validate(make_product(variants=[v("A-1")]), TENANT)
    assert ("duplicate_sku", {"where": "active_catalog"}) == (problem.rule, problem.values)


def test_the_same_sku_in_another_tenant_is_allowed():
    seed_active(tenant="other", sku="A-1")
    assert [] == validate(make_product(variants=[v("A-1")]), TENANT)


def test_a_draft_does_not_collide_with_drafts_outside_its_batch():
    seed_active(sku="Z-9")
    other_draft = make_product(variants=[v("A-1")])
    assert [] == validate(make_product(variants=[v("A-1")]), TENANT, batch=[])
    assert other_draft.id


def test_a_duplicate_only_inside_the_batch_is_caught():
    mine = make_product(variants=[v("A-1")])
    sibling = make_product(variants=[v("A-1")])
    [problem] = validate(mine, TENANT, batch=[mine, sibling])
    assert ("duplicate_sku", {"where": "batch"}) == (problem.rule, problem.values)


def test_a_product_does_not_collide_with_itself():
    product = seed_active(sku="A-1")
    assert [] == validate(product, TENANT, batch=[product])


def test_two_variants_of_one_product_with_the_same_sku_collide():
    product = make_product(variants=[v("A-1", size="M"), v("A-1", size="L")])
    assert ["duplicate_sku", "duplicate_sku"] == rules(validate(product, TENANT))


def test_variants_with_different_option_names_are_inconsistent():
    product = make_product(variants=[v("A-1", colour="Black", size="M"), v("A-2", size="L")])
    [problem] = validate(product, TENANT)
    assert "inconsistent_options" == problem.rule
    assert [["colour", "size"], ["size"]] == problem.values["option_names"]


def test_two_variants_with_the_same_options_are_duplicates():
    product = make_product(variants=[v("A-1", size="M"), v("A-2", size="M")])
    [problem] = validate(product, TENANT)
    assert ("duplicate_options", {"options": {"size": "M"}, "count": 2}) == (problem.rule, problem.values)


@pytest.mark.parametrize("field", ["supplier", "title", "product_type"])
def test_a_blank_product_field_is_missing(field):
    product = make_product(**{field: "  "})
    [problem] = validate(product, TENANT)
    assert ("missing_field", {"field": field}) == (problem.rule, problem.values)


def test_a_blank_sku_is_missing():
    [problem] = validate(make_product(variants=[v(" ")]), TENANT)
    assert ("missing_field", " ") == (problem.rule, problem.sku)
