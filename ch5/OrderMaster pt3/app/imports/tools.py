"""Host implementations of the agent's tools (FR-009 to FR-014).

Every tool takes a RunContext, built by the host from the run, and a validated
argument model. No argument model has a tenant field and every model forbids
unknown fields, so the tenant can only come from the run (FR-011). No tool can
publish, change an ACTIVE product or reach anything outside OrderMaster
(FR-010): writes go to the run's own sandbox.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from statistics import median, quantiles
from typing import Callable, Optional

from pydantic import Field

import app.imports.store as store
from app.catalog import service as catalog
from app.catalog.models import ProductStatus
from app.imports import exit_check, mapping as mapping_module, sandbox, sheet as sheet_module
from app.imports.models import (ColumnMapping, MappingIn, Merge, Override, PricingIn, PricingRule, ReasonCode,
                                RowException, Strict)
from app.imports.trajectory import record


class ToolError(Exception):
    """A refusal the agent should read and act on; dispatch returns it as an error result."""


@dataclass(frozen=True)
class RunContext:
    run_id: str
    tenant_id: str
    supplier: str

    @property
    def run(self):
        return store.runs[self.run_id]


# --- Argument models (unknown fields forbidden) ---------------------------------

class NoArgs(Strict):
    pass


class ReadRowsArgs(Strict):
    start: int = Field(ge=1)
    count: int = Field(ge=1, le=sheet_module.READ_LIMIT)


class SearchArgs(Strict):
    text: Optional[str] = None
    supplier: Optional[str] = None
    supplier_skus: Optional[list[str]] = Field(default=None, max_length=50)
    product_type: Optional[str] = None


class PricingProfileArgs(Strict):
    product_type: str = Field(min_length=1)


class OverrideArgs(Override):
    pass


class MergeArgs(Merge):
    pass


class ExceptionArgs(Strict):
    row_ids: list[str] = Field(min_length=1)
    reason_code: ReasonCode
    note: Optional[str] = None


class AskArgs(Strict):
    question: str = Field(min_length=1)


# --- Read tools ---------------------------------------------------------------

def profile_sheet(ctx: RunContext, args: NoArgs) -> dict:
    return sheet_module.profile(ctx.run.sheet)


def read_rows(ctx: RunContext, args: ReadRowsArgs) -> dict:
    return {"rows": sheet_module.rows(ctx.run.sheet, args.start, args.count)}


def search_catalog(ctx: RunContext, args: SearchArgs) -> dict:
    found = catalog.search(ctx.tenant_id, text=args.text, supplier=args.supplier, product_type=args.product_type)
    if args.supplier_skus:
        wanted = set(args.supplier_skus)
        found = [p for p in found if wanted & {v.supplier_sku for v in p.variants}]
    return {"products": [
        {"id": p.id, "title": p.title, "product_type": p.product_type,
         "skus": [v.sku for v in p.variants], "supplier_skus": [v.supplier_sku for v in p.variants if v.supplier_sku]}
        for p in found[:50]
    ]}


def _ending(price: Decimal) -> str:
    cents = f"{price:.2f}"[-3:]
    return cents if cents in {".99", ".95", ".00"} else "other"


def pricing_profile(ctx: RunContext, args: PricingProfileArgs) -> dict:
    variants = [v for p in catalog.search(ctx.tenant_id, product_type=args.product_type) for v in p.variants]
    if not variants:
        return {"product_type": args.product_type, "count": 0}
    ratios = sorted(float(v.price / v.cost) for v in variants)
    q = quantiles(ratios, n=4) if len(ratios) > 1 else [ratios[0]] * 3
    endings = Counter(_ending(v.price) for v in variants)
    return {
        "product_type": args.product_type,
        "count": len(variants),
        "price_to_cost": {"median": round(median(ratios), 3), "q1": round(q[0], 3), "q3": round(q[2], 3)},
        "endings": {k: round(n / len(variants), 2) for k, n in sorted(endings.items())},
    }


def get_merchant_preferences(ctx: RunContext, args: NoArgs) -> dict:
    prefs = store.preferences.get(ctx.tenant_id)
    if prefs is None:
        return {"preferences": None}
    return {"preferences": prefs.model_dump(mode="json", exclude={"tenant_id"})}


# --- Sandbox writes -------------------------------------------------------------

def _known_rows(ctx: RunContext, row_ids: list[str]) -> None:
    known = {r.row_id for r in ctx.run.sheet.rows}
    unknown = [r for r in row_ids if r not in known]
    if unknown:
        raise ToolError(f"unknown row ids: {', '.join(unknown[:10])}")


def set_mapping(ctx: RunContext, args: MappingIn) -> dict:
    run = ctx.run
    try:
        mapping_module.check_mapping(run.sheet, args)
    except mapping_module.MappingRejected as rejected:
        raise ToolError(str(rejected))
    version = ColumnMapping(**args.model_dump(), version=len(run.mapping_versions) + 1)
    run.mapping_versions.append(version)
    run.approved_mapping_used = False
    record(run, "mapping_version", **version.model_dump(mode="json"))
    return sandbox.rebuild(run)


def set_pricing(ctx: RunContext, args: PricingIn) -> dict:
    run = ctx.run
    version = PricingRule(**args.model_dump(), version=len(run.rule_versions) + 1)
    run.rule_versions.append(version)
    record(run, "rule_version", **version.model_dump(mode="json"))
    return sandbox.rebuild(run)


def override_row(ctx: RunContext, args: OverrideArgs) -> dict:
    _known_rows(ctx, [args.row_id])
    ctx.run.overrides.append(Override(**args.model_dump()))
    return sandbox.rebuild(ctx.run)


def merge_into(ctx: RunContext, args: MergeArgs) -> dict:
    _known_rows(ctx, args.row_ids)
    try:
        product = catalog.get_product(ctx.tenant_id, args.product_id)
    except catalog.ProductNotVisible:
        raise ToolError(f"no product {args.product_id}")
    if ProductStatus.ACTIVE != product.status or product.supplier.lower() != ctx.supplier.lower():
        raise ToolError("merge_into needs an ACTIVE product of the same supplier")
    ctx.run.merges.append(Merge(**args.model_dump()))
    return sandbox.rebuild(ctx.run)


def mark_exception(ctx: RunContext, args: ExceptionArgs) -> dict:
    _known_rows(ctx, args.row_ids)
    for row_id in args.row_ids:
        ctx.run.exceptions.append(RowException(row_id=row_id, reason_code=args.reason_code, note=args.note))
    return sandbox.rebuild(ctx.run)


# --- Control --------------------------------------------------------------------

def ask_merchant(ctx: RunContext, args: AskArgs) -> dict:
    ctx.run.pending_question = args.question
    return {"paused": True, "detail": "the run waits for the merchant's answer"}


def finish(ctx: RunContext, args: NoArgs) -> dict:
    result = exit_check.check(ctx.run)
    return result.model_dump(mode="json")


TOOLS: dict[str, tuple[str, type, Callable]] = {
    "ask_merchant": ("Pause the run and ask the merchant one question.", AskArgs, ask_merchant),
    "finish": ("Ask the host to run the exit check. The run moves to review only if it passes.", NoArgs, finish),
    "get_merchant_preferences": ("The merchant's pricing preferences.", NoArgs, get_merchant_preferences),
    "mark_exception": ("Skip rows, with a reason code.", ExceptionArgs, mark_exception),
    "merge_into": ("Stage rows as new variants of, or a cost refresh for, an existing ACTIVE product.",
                   MergeArgs, merge_into),
    "override_row": ("Correct one parsed field of one row, with a reason. Prices cannot be overridden.",
                     OverrideArgs, override_row),
    "pricing_profile": ("Price-to-cost ratios and price endings of the merchant's ACTIVE products of a type.",
                        PricingProfileArgs, pricing_profile),
    "profile_sheet": ("Columns of the sheet with fill rate, kind and sample values.", NoArgs, profile_sheet),
    "read_rows": ("Up to 50 rows of the sheet by position.", ReadRowsArgs, read_rows),
    "search_catalog": ("Search the merchant's ACTIVE products.", SearchArgs, search_catalog),
    "set_mapping": ("Declare how to read the sheet. The host parses every row from it.", MappingIn, set_mapping),
    "set_pricing": ("Declare the pricing rule. The host prices every draft from it.", PricingIn, set_pricing),
}

WRITE_TOOLS = {"set_mapping", "set_pricing", "override_row", "merge_into", "mark_exception"}
