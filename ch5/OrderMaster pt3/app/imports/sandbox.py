"""The run's sandbox: drafts rebuilt from the mapping, the rule and the
corrections after every write (FR-013, FR-014).

compute() is pure: the exit check, the summary and the recommend preview all
read the same state. rebuild() also writes the drafts to the catalog, locked
to the run, except on the recommend rung where nothing is written before
publish (FR-033).
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from app.catalog import service as catalog
from app.catalog.models import Product, ProductStatus, Variant
from app.catalog.validation import validate
from app.imports import mapping as mapping_module
from app.imports.mapping import DiscontinuedRow, ParsedRow, RowProblem
from app.imports.models import ImportRun, Merge, RowException, Rung
from app.imports.pricing import NoPricing, price_for

MAX_PRICE = Decimal("1000000")
FAILING_SHOWN = 20


@dataclass
class State:
    rows: list[str]
    parsed: dict[str, ParsedRow] = field(default_factory=dict)
    prices: dict[str, Decimal] = field(default_factory=dict)          # row_id -> computed price
    drafts: list[Product] = field(default_factory=list)
    draft_rows: dict[str, list[str]] = field(default_factory=dict)    # product_id -> row_ids
    merged_rows: list[str] = field(default_factory=list)
    exceptions: list[RowException] = field(default_factory=list)      # explicit, then derived
    row_problems: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    @property
    def drafted_rows(self) -> list[str]:
        return [r for rows in self.draft_rows.values() for r in rows]


def product_id(run_id: str, group_key: str) -> str:
    """Stable across rebuilds, so a draft keeps its id while the run works."""
    return f"{run_id[:8]}-{hashlib.sha1(f'{run_id}|{group_key}'.encode()).hexdigest()[:12]}"


def _price(row: ParsedRow, run: ImportRun) -> Decimal:
    """Raises NoPricing; returns the price or raises ValueError when out of range."""
    price = price_for(row.cost, row.product_type, run.rule, row.map_price)
    if price > MAX_PRICE:
        raise ValueError("price_out_of_range")
    return price


def compute(run: ImportRun) -> State:
    state = State(rows=[r.row_id for r in run.sheet.rows])
    state.merged_rows = [r for m in run.merges for r in m.row_ids]
    state.exceptions = list(run.exceptions)
    if run.mapping is None:
        return state
    merged = set(state.merged_rows)
    excepted = {e.row_id for e in run.exceptions}

    candidates: dict[str, list[ParsedRow]] = {}
    for item in mapping_module.apply(run.sheet, run.mapping, run.overrides):
        rid = item.row_id
        if isinstance(item, DiscontinuedRow):
            if rid not in excepted and rid not in merged:
                state.exceptions.append(RowException(row_id=rid, reason_code="discontinued", note="marked in the sheet"))
            continue
        if rid in excepted:
            continue
        if isinstance(item, RowProblem):
            state.row_problems[rid].append(item.code)
            continue
        state.parsed[rid] = item
        if run.rule is None:
            state.row_problems[rid].append("no_rule")
            continue
        try:
            state.prices[rid] = _price(item, run)
        except NoPricing:
            state.row_problems[rid].append("no_pricing_for_type")
            continue
        except ValueError as e:
            state.row_problems[rid].append(str(e))
            continue
        if rid not in merged:
            candidates.setdefault(item.group_key, []).append(item)

    now = datetime.now(timezone.utc)
    for key, group in candidates.items():
        first = group[0]
        pid = product_id(run.id, key)
        state.drafts.append(Product(
            id=pid, tenant_id=run.tenant_id, supplier=run.supplier, title=first.title,
            product_type=first.product_type, created_by=f"import:{run.id}", batch_id=run.id,
            locked=True, created_at=now,
            variants=[Variant(sku=r.sku, supplier_sku=r.supplier_sku, options=r.options, cost=r.cost,
                              price=state.prices[r.row_id], compare_at=r.compare_at) for r in group],
        ))
        state.draft_rows[pid] = [r.row_id for r in group]

    for draft in state.drafts:
        rows_by_sku = {state.parsed[r].sku: r for r in state.draft_rows[draft.id]}
        for problem in validate(draft, run.tenant_id, state.drafts):
            rows = [rows_by_sku[problem.sku]] if problem.sku in rows_by_sku else state.draft_rows[draft.id]
            for r in rows:
                state.row_problems[r].append(f"draft_invalid:{problem.rule}")
    _check_merges(run, state)
    return state


def merge_variants(run: ImportRun, merge: Merge, state: State) -> tuple[Optional[Product], list[Variant], Optional[str]]:
    """The target product and the variants it would have after `merge`, or the
    reason the merge cannot apply. The sandbox and the publisher both use this,
    so a merge is checked before review exactly as it is applied at publish."""
    try:
        product = catalog.get_product(run.tenant_id, merge.product_id)
    except catalog.ProductNotVisible:
        return None, [], "product_not_found"
    if ProductStatus.ACTIVE != product.status:
        return product, [], "product_not_active"
    rows = [state.parsed[r] for r in merge.row_ids]
    variants = [v.model_copy() for v in product.variants]
    if merge.kind == "new_variants":
        variants += [Variant(sku=r.sku, supplier_sku=r.supplier_sku, options=r.options, cost=r.cost,
                             price=state.prices[r.row_id], compare_at=r.compare_at) for r in rows]
        return product, variants, None
    for r in rows:
        match = [v for v in variants if v.sku == r.sku]
        if len(match) != 1:
            return product, [], f"no variant with sku {r.sku}"
        match[0].cost, match[0].price = r.cost, state.prices[r.row_id]
    return product, variants, None


def _check_merges(run: ImportRun, state: State) -> None:
    """A merge that would fail at publish is a problem before review (found by the real-model run)."""
    for merge in run.merges:
        if any(r not in state.prices or state.row_problems.get(r) for r in merge.row_ids):
            continue  # its rows are already reported as unreadable or unpriced
        product, variants, reason = merge_variants(run, merge, state)
        if reason is None:
            reasons = sorted({p.rule for p in validate(product.model_copy(update={"variants": variants}), run.tenant_id)})
        else:
            reasons = [reason]
        for r in merge.row_ids:
            state.row_problems[r] += [f"merge_invalid:{why}" for why in reasons]


def unaccounted(state: State) -> list[str]:
    accounted = set(state.drafted_rows) | set(state.merged_rows) | {e.row_id for e in state.exceptions}
    return [r for r in state.rows if r not in accounted]


def summary(run: ImportRun, state: State) -> dict:
    """What the agent sees after every write: counts and row ids only (FR-012, FR-014)."""
    failing = [{"row_id": r, "problems": sorted(set(codes))} for r, codes in state.row_problems.items() if codes]
    failing.sort(key=lambda f: state.rows.index(f["row_id"]))
    return {
        "rows": len(state.rows),
        "parsed": len(state.parsed),
        "drafts": len(state.drafted_rows),
        "merges": len(state.merged_rows),
        "exceptions": len(state.exceptions),
        "overrides": len(run.overrides),
        "unaccounted": len(unaccounted(state)),
        "failing": failing[:FAILING_SHOWN],
        "failing_count": len(failing),
    }


def rebuild(run: ImportRun) -> dict:
    state = compute(run)
    if Rung.RECOMMEND != run.rung:
        catalog.delete_batch(run.id)
        catalog.store_drafts(state.drafts)
    return summary(run, state)
