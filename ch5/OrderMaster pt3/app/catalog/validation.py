"""The one set of catalog rules (FR-002, FR-003).

Manual drafts and imported drafts are both checked here and nowhere else
(SC-008). A problem names the product, the variant's SKU when there is one,
the rule, and the values involved.
"""

from __future__ import annotations

from collections import Counter
from typing import Iterable, Optional

import app.catalog.store as store
from app.catalog.models import Product, ProductStatus, ValidationProblem


def _money(value) -> Optional[float]:
    return None if value is None else float(value)


def _active_skus(tenant_id: str, exclude_id: str) -> set[str]:
    return {
        v.sku
        for p in store.products.values()
        if p.tenant_id == tenant_id and ProductStatus.ACTIVE == p.status and p.id != exclude_id
        for v in p.variants
    }


def validate(product: Product, tenant_id: str, batch: Iterable[Product] = ()) -> list[ValidationProblem]:
    """Every FR-002 problem with `product`. `batch` is the other drafts made
    together with it (an import run's drafts); SKUs must be unique among them too."""
    problems: list[ValidationProblem] = []

    def problem(rule, sku=None, **values):
        problems.append(ValidationProblem(product_id=product.id, sku=sku, rule=rule, values=values))

    for name in ("supplier", "title", "product_type"):
        if not getattr(product, name).strip():
            problem("missing_field", field=name)

    taken = _active_skus(tenant_id, product.id)
    in_batch = Counter(v.sku for p in batch if p.id != product.id for v in p.variants)
    own = Counter(v.sku for v in product.variants)

    for v in product.variants:
        if not v.sku.strip():
            problem("missing_field", sku=v.sku, field="sku")
        if v.price <= v.cost:
            problem("price_not_above_cost", sku=v.sku, price=_money(v.price), cost=_money(v.cost))
        if v.compare_at is not None and v.compare_at <= v.price:
            problem("compare_at_not_above_price", sku=v.sku, compare_at=_money(v.compare_at), price=_money(v.price))
        if v.sku in taken:
            problem("duplicate_sku", sku=v.sku, where="active_catalog")
        elif in_batch[v.sku] or own[v.sku] > 1:
            problem("duplicate_sku", sku=v.sku, where="batch")

    option_keys = {frozenset(v.options) for v in product.variants}
    if len(option_keys) > 1:
        problem("inconsistent_options", option_names=sorted(sorted(k) for k in option_keys))
    seen = Counter(tuple(sorted(v.options.items())) for v in product.variants)
    for options, count in seen.items():
        if count > 1:
            problem("duplicate_options", options=dict(options), count=count)

    return problems
