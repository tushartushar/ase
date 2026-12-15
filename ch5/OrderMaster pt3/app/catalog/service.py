"""Catalog operations (spec 007 FR-001 to FR-007).

publish_product is the only code that makes a product ACTIVE (research R15):
the product's status changes here and nowhere else.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional
from uuid import uuid4

import app.catalog.store as store
from app.catalog.models import Product, ProductIn, ProductStatus, ValidationProblem, Variant
from app.catalog.validation import validate


class ProductNotVisible(Exception):
    """Missing, or another tenant's: the two are indistinguishable (FR-007)."""


class ProductNotEditable(Exception):
    """Not a draft, or a draft an open import run still owns."""


class ProductNotPublishable(Exception):
    def __init__(self, problems: list[ValidationProblem]) -> None:
        self.problems = problems
        super().__init__(f"{len(problems)} validation problem(s)")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get_product(tenant_id: str, product_id: str) -> Product:
    product = store.products.get(product_id)
    if product is None or product.tenant_id != tenant_id:
        raise ProductNotVisible(product_id)
    return product


def _editable(tenant_id: str, product_id: str) -> Product:
    product = get_product(tenant_id, product_id)
    if ProductStatus.DRAFT != product.status or product.locked:
        raise ProductNotEditable(product_id)
    return product


def new_product(tenant_id: str, body: ProductIn, created_by: str, batch_id: Optional[str] = None,
                locked: bool = False, product_id: Optional[str] = None) -> Product:
    """A DRAFT product, not yet stored."""
    pid = product_id or uuid4().hex
    return Product(
        id=pid,
        tenant_id=tenant_id,
        supplier=body.supplier,
        title=body.title,
        product_type=body.product_type,
        variants=[Variant(**v.model_dump()) for v in body.variants],
        created_by=created_by,
        batch_id=batch_id or f"manual:{pid}",
        locked=locked,
        created_at=_now(),
    )


def create_draft(tenant_id: str, body: ProductIn) -> Product:
    product = new_product(tenant_id, body, created_by="manual")
    store.products[product.id] = product
    return product


def replace_draft(tenant_id: str, product_id: str, body: ProductIn) -> Product:
    old = _editable(tenant_id, product_id)
    product = new_product(tenant_id, body, created_by=old.created_by, batch_id=old.batch_id, product_id=old.id)
    store.products[product.id] = product.model_copy(update={"created_at": old.created_at})
    return store.products[product.id]


def delete_draft(tenant_id: str, product_id: str) -> None:
    _editable(tenant_id, product_id)
    del store.products[product_id]


def batch(batch_id: str) -> list[Product]:
    return [p for p in store.products.values() if p.batch_id == batch_id]


def validate_product(tenant_id: str, product_id: str) -> list[ValidationProblem]:
    product = get_product(tenant_id, product_id)
    siblings = batch(product.batch_id) if product.batch_id else []
    return validate(product, tenant_id, siblings)


def search(tenant_id: str, text: Optional[str] = None, supplier: Optional[str] = None,
           supplier_sku: Optional[str] = None, product_type: Optional[str] = None,
           include_drafts: bool = False) -> list[Product]:
    """ACTIVE products only, unless the owning tenant asks for its drafts too (FR-005)."""
    def matches(p: Product) -> bool:
        if p.tenant_id != tenant_id:
            return False
        if not include_drafts and ProductStatus.ACTIVE != p.status:
            return False
        if text and text.lower() not in p.title.lower():
            return False
        if supplier and supplier.lower() != p.supplier.lower():
            return False
        if supplier_sku and supplier_sku not in {v.supplier_sku for v in p.variants}:
            return False
        return not product_type or product_type == p.product_type

    return sorted((p for p in store.products.values() if matches(p)), key=lambda p: (p.title, p.id))


def publish_product(tenant_id: str, product_id: str, ledger_key: Optional[str] = None) -> Product:
    """Make a valid draft ACTIVE. Repeating it on an ACTIVE product changes nothing."""
    product = get_product(tenant_id, product_id)
    if ProductStatus.ACTIVE == product.status:
        return product
    if product.locked:
        raise ProductNotEditable(product_id)
    problems = validate_product(tenant_id, product_id)
    key = ledger_key or f"manual:{product_id}"
    if problems:
        store.publish_ledger[key] = {"product_id": product_id, "outcome": "refused",
                                     "reason": ", ".join(sorted({p.rule for p in problems}))}
        raise ProductNotPublishable(problems)
    product.status = ProductStatus.ACTIVE
    product.published_at = _now()
    product.batch_id = None
    store.publish_ledger[key] = {"product_id": product_id, "outcome": "published", "reason": None}
    return product


def set_locked(product_ids: Iterable[str], locked: bool) -> None:
    for pid in product_ids:
        store.products[pid].locked = locked


def store_drafts(products: Iterable[Product]) -> None:
    for product in products:
        store.products[product.id] = product


def delete_batch(batch_id: str) -> None:
    for product in batch(batch_id):
        del store.products[product.id]


def replace_variants(tenant_id: str, product_id: str, variants: list[Variant], ledger_key: str) -> list[ValidationProblem]:
    """Change an ACTIVE product's variants, as an import merge does, if the
    result still validates. Returns the problems; empty means applied."""
    product = get_product(tenant_id, product_id)
    candidate = product.model_copy(update={"variants": variants})
    problems = validate(candidate, tenant_id)
    if not problems:
        product.variants = variants
    store.publish_ledger[ledger_key] = {"product_id": product_id, "outcome": "refused" if problems else "merged",
                                        "reason": ", ".join(sorted({p.rule for p in problems})) or None}
    return problems
