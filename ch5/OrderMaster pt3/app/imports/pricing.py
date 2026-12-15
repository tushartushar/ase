"""Prices come from the rule and nowhere else (FR-013, FR-013a, research R9).

Unit cost is rounded to cents before the markup. Markups are above 1 and
rounding only goes up, so a computed price is always above the stored cost.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Optional

from app.imports.models import PriceEntry, PricingIn

CENT = Decimal("0.01")


class NoPricing(Exception):
    """The rule has no entry for this product type and no fallback."""


def unit_cost(cost: Decimal, cost_per: str, pack_size: Optional[int]) -> Decimal:
    raw = cost / pack_size if cost_per == "pack" and pack_size else cost
    return raw.quantize(CENT, rounding=ROUND_HALF_UP)


def _ending(raw: Decimal, cents: Decimal) -> Decimal:
    whole = raw.to_integral_value(rounding="ROUND_FLOOR")
    candidate = whole + cents
    return candidate if candidate >= raw else candidate + 1


def round_price(raw: Decimal, mode: str) -> Decimal:
    """The smallest price of the mode's form that is at least `raw`."""
    if mode == "end_99":
        return _ending(raw, Decimal("0.99"))
    if mode == "end_95":
        return _ending(raw, Decimal("0.95"))
    if mode == "whole":
        return raw.to_integral_value(rounding=ROUND_CEILING).quantize(CENT)
    return raw.quantize(CENT, rounding=ROUND_CEILING)


def entry_for(rule: PricingIn, product_type: str) -> PriceEntry:
    entry = rule.by_type.get(product_type) or rule.fallback
    if entry is None:
        raise NoPricing(product_type)
    return entry


def price_for(cost: Decimal, product_type: str, rule: PricingIn, map_price: Optional[Decimal] = None) -> Decimal:
    """`cost` is the unit cost already rounded to cents."""
    entry = entry_for(rule, product_type)
    price = round_price(cost * entry.markup, entry.rounding)
    if rule.respect_map and map_price is not None:
        price = max(price, map_price)
    return price
