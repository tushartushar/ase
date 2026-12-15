"""Pricing from the rule (spec 007 FR-013, FR-013a, research R9)."""

from decimal import Decimal as D

import pytest

from app.imports.models import PriceEntry, PricingIn
from app.imports.pricing import NoPricing, entry_for, price_for, round_price, unit_cost


@pytest.mark.parametrize("raw,mode,expected", [
    ("88.00", "end_99", "88.99"),
    ("87.99", "end_99", "87.99"),
    ("87.995", "end_99", "88.99"),
    ("10", "end_99", "10.99"),
    ("88.96", "end_95", "89.95"),
    ("88.95", "end_95", "88.95"),
    ("88.01", "whole", "89.00"),
    ("88", "whole", "88.00"),
    ("88.001", "cents", "88.01"),
    ("88.00", "cents", "88.00"),
])
def test_rounding_gives_the_smallest_price_of_the_form_at_least_raw(raw, mode, expected):
    assert D(expected) == round_price(D(raw), mode)


def test_unit_cost_divides_a_pack_and_rounds_to_cents():
    assert D("4.50") == unit_cost(D("54.00"), "pack", 12)
    assert D("0.09") == unit_cost(D("1.02"), "pack", 12)   # 0.085 rounds half up
    assert D("54.00") == unit_cost(D("54"), "unit", 12)
    assert D("54.00") == unit_cost(D("54"), "pack", None)


RULE = PricingIn(by_type={"jacket": PriceEntry(markup=D("2.2"), rounding="end_99")},
                 fallback=PriceEntry(markup=D("2"), rounding="whole"))


def test_a_type_uses_its_entry_else_the_fallback():
    assert D("136.99") == price_for(D("62.00"), "jacket", RULE)
    assert D("15.00") == price_for(D("7.50"), "hat", RULE)


def test_no_entry_and_no_fallback_is_no_pricing():
    with pytest.raises(NoPricing):
        entry_for(PricingIn(by_type={}), "hat")


def test_respecting_map_raises_the_price_to_map():
    respecting = RULE.model_copy(update={"respect_map": True})
    assert D("159.99") == price_for(D("62.00"), "jacket", respecting, map_price=D("159.99"))
    assert D("136.99") == price_for(D("62.00"), "jacket", respecting, map_price=D("99.00"))
    assert D("136.99") == price_for(D("62.00"), "jacket", RULE, map_price=D("159.99"))
