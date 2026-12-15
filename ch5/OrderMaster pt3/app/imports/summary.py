"""The review summary and the batch hash (FR-023, FR-024, research R10).

Built only from host records: the run and the catalog. Nothing the agent
wrote about its work appears here.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Optional

from app.catalog import service as catalog
from app.catalog.models import Product
from app.imports.models import ImportRun, Rung
from app.imports.sandbox import State, compute

PREVIEW_SIZE = 5


def _drafts(run: ImportRun, state: State) -> list[Product]:
    """Stored drafts, so the hash sees any change made to them; computed on recommend."""
    return state.drafts if Rung.RECOMMEND == run.rung else catalog.batch(run.id)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _draft_fields(product: Product) -> dict:
    return {
        "title": product.title, "product_type": product.product_type, "supplier": product.supplier,
        "variants": sorted(
            ({"sku": v.sku, "supplier_sku": v.supplier_sku, "options": v.options, "cost": str(v.cost),
              "price": str(v.price), "compare_at": None if v.compare_at is None else str(v.compare_at)}
             for v in product.variants), key=lambda v: v["sku"]),
    }


def batch_hash(run: ImportRun, state: Optional[State] = None) -> str:
    state = state or compute(run)
    content = {
        "mapping": run.mapping.model_dump(mode="json", exclude={"version"}) if run.mapping else None,
        "rule": run.rule.model_dump(mode="json", exclude={"version"}) if run.rule else None,
        "merges": [m.model_dump(mode="json") for m in run.merges],
        "overrides": [o.model_dump(mode="json") for o in run.overrides],
        "exceptions": [e.model_dump(mode="json") for e in state.exceptions],
    }
    if Rung.RECOMMEND != run.rung:
        content["drafts"] = sorted((_draft_fields(p) for p in _drafts(run, state)), key=_canonical)
    return hashlib.sha256(_canonical(content).encode()).hexdigest()


def _sample(row_ids: list[str], title: str, variant) -> dict:
    return {"row_ids": row_ids, "title": title, "sku": variant.sku, "cost": float(variant.cost),
            "price": float(variant.price), "compare_at": None if variant.compare_at is None else float(variant.compare_at)}


def build(run: ImportRun) -> Optional[dict]:
    if run.mapping is None:
        return None
    state = compute(run)
    sku_rows = {state.parsed[r].sku: r for rows in state.draft_rows.values() for r in rows}
    variants = [(p, v) for p in _drafts(run, state) for v in p.variants]
    samples = [_sample([sku_rows[v.sku]] if v.sku in sku_rows else [], p.title, v) for p, v in variants]
    with_gap = [s for s in samples if s["compare_at"] is not None]
    failing = [r for r, codes in state.row_problems.items() if codes]
    assumptions = list(run.mapping.assumptions) + (list(run.rule.assumptions) if run.rule else [])
    result = {
        "mapping": run.mapping.model_dump(mode="json"),
        "rule": run.rule.model_dump(mode="json") if run.rule else None,
        "assumptions": assumptions,
        "counts": {
            "rows": len(state.rows),
            "drafts": len(state.drafted_rows),
            "merges": len(state.merged_rows),
            "overrides": len(run.overrides),
            "failing_rows": len(failing),
            "exceptions_by_reason": dict(Counter(e.reason_code for e in state.exceptions)),
        },
        "overrides": [o.model_dump(mode="json") for o in run.overrides],
        "exceptions": [e.model_dump(mode="json") for e in state.exceptions],
        "samples": {
            "most_expensive": max(samples, key=lambda s: s["price"]) if samples else None,
            "least_expensive": min(samples, key=lambda s: s["price"]) if samples else None,
            "largest_compare_at_gap": max(with_gap, key=lambda s: s["compare_at"] - s["price"]) if with_gap else None,
        },
        "batch_hash": batch_hash(run, state),
    }
    if Rung.RECOMMEND == run.rung:
        result["preview"] = samples[:PREVIEW_SIZE]
    return result
