"""Shared fixtures for the catalog tests (spec 007)."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import app.catalog.store as catalog_store
from app.catalog.models import Product, ProductStatus, Variant

TENANT = "acme"


def reset_catalog():
    catalog_store.products.clear()
    catalog_store.publish_ledger.clear()


def product_in(**overrides) -> dict:
    """A valid two-variant body for POST /products."""
    body = {
        "supplier": "Larkspur Outdoor",
        "title": "Ridge Shell",
        "product_type": "jacket",
        "variants": [
            {"sku": "RS-BLK-M", "supplier_sku": "LK-100-M", "options": {"colour": "Black", "size": "M"},
             "cost": 40.0, "price": 87.99, "compare_at": 99.0},
            {"sku": "RS-BLK-L", "supplier_sku": "LK-100-L", "options": {"colour": "Black", "size": "L"},
             "cost": 40.0, "price": 87.99},
        ],
    }
    body.update(overrides)
    return body


def make_product(tenant=TENANT, status=ProductStatus.DRAFT, variants=None, product_id=None, **fields) -> Product:
    """Build a product without storing it."""
    pid = product_id or uuid4().hex
    values = dict(
        id=pid, tenant_id=tenant, supplier="Larkspur Outdoor", title="Ridge Shell", product_type="jacket",
        status=status, created_by="manual", batch_id=None if status == ProductStatus.ACTIVE else f"manual:{pid}",
        created_at=datetime.now(timezone.utc),
        variants=variants or [Variant(sku="RS-1", cost=Decimal("40.00"), price=Decimal("87.99"))],
    )
    values.update(fields)
    return Product(**values)


def seed_active(tenant=TENANT, sku="RS-1", **fields) -> Product:
    variants = fields.pop("variants", None) or [Variant(sku=sku, cost=Decimal("40.00"), price=Decimal("87.99"))]
    product = make_product(tenant=tenant, status=ProductStatus.ACTIVE, variants=variants, **fields)
    catalog_store.products[product.id] = product
    return product


def catalog(client, method, path, tenant=TENANT, body=None, params=None):
    headers = {} if tenant is None else {"X-Tenant-Id": tenant}
    return client.request(method, path, headers=headers, json=body, params=params)
