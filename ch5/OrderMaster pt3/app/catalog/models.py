"""Catalog entities (spec 007 data-model.md, Catalog). Governed by api/catalog.openapi.yaml."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer

CENT = Decimal("0.01")


def _whole_cents(value: Decimal) -> Decimal:
    """Money is whole cents. The contract says multipleOf 0.01, so 0.005 is
    refused, never rounded (rounding would accept what the contract rejects)."""
    if value != value.quantize(CENT):
        raise ValueError("must be a whole number of cents")
    return value.quantize(CENT)


# Decimal inside, a JSON number outside (pydantic would otherwise emit a string).
Money = Annotated[
    Decimal,
    Field(gt=0, le=1_000_000, allow_inf_nan=False),
    AfterValidator(_whole_cents),
    PlainSerializer(float, return_type=float, when_used="json"),
]


class ProductStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"


class VariantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(min_length=1)
    supplier_sku: Optional[str] = None
    options: dict[str, str] = Field(default_factory=dict)
    cost: Money
    price: Money
    compare_at: Optional[Money] = None


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier: str = Field(min_length=1)
    title: str = Field(min_length=1)
    product_type: str = Field(pattern=r"^[a-z0-9_]+$")
    variants: list[VariantIn] = Field(min_length=1)


class Variant(VariantIn):
    model_config = ConfigDict(extra="forbid")


class Product(BaseModel):
    id: str
    tenant_id: str
    supplier: str
    title: str
    product_type: str
    status: ProductStatus = ProductStatus.DRAFT
    variants: list[Variant]
    created_by: str
    batch_id: Optional[str] = None
    # True while the owning import run is open; the import host sets and
    # clears it, so the catalog never needs to know about runs (R1).
    locked: bool = False
    created_at: datetime
    published_at: Optional[datetime] = None


Rule = Literal[
    "price_not_above_cost",
    "compare_at_not_above_price",
    "duplicate_sku",
    "inconsistent_options",
    "duplicate_options",
    "missing_field",
]


class ValidationProblem(BaseModel):
    product_id: str
    sku: Optional[str] = None
    rule: Rule
    values: dict
