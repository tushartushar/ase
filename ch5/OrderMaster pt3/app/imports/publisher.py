"""Publishing exactly the batch the merchant reviewed (FR-025 to FR-027, FR-035, research R10, R11)."""

from __future__ import annotations

from datetime import datetime, timezone

import app.imports.store as store
from app.catalog import service as catalog
from app.imports import lifecycle, summary
from app.imports.models import ApprovedMapping, ImportRun, Merge, PublishOutcome, Rung, RunStatus
from app.imports.sandbox import State, compute, merge_variants


class StaleBatch(Exception):
    """The hash sent, or the batch itself, no longer matches what was reviewed (409)."""


def _apply_merge(run: ImportRun, merge: Merge, state: State) -> list[str]:
    """Apply one merge to its ACTIVE product. Returns the reasons it failed, if any."""
    product, variants, reason = merge_variants(run, merge, state)
    if reason is not None:
        return [reason]
    problems = catalog.replace_variants(run.tenant_id, product.id, variants, ledger_key=f"{run.id}:{merge.row_ids[0]}")
    return sorted({p.rule for p in problems})


def publish(run: ImportRun, batch_hash: str) -> PublishOutcome:
    if run.status in (RunStatus.PUBLISHED, RunStatus.PARTIALLY_PUBLISHED):
        return run.publish_outcome
    state = compute(run)
    current = summary.batch_hash(run, state)
    if batch_hash != run.reviewed_hash or current != run.reviewed_hash:
        raise StaleBatch("the batch changed since it was reviewed")
    lifecycle.transition(run, RunStatus.PUBLISHING, reason="publish")
    run.published_hash = current

    if Rung.RECOMMEND == run.rung:
        catalog.store_drafts(state.drafts)        # recommend: drafts exist from here on (FR-033)
    drafts = catalog.batch(run.id)
    catalog.set_locked([p.id for p in drafts], False)

    outcome = PublishOutcome()
    for product in sorted(drafts, key=lambda p: state.rows.index(state.draft_rows[p.id][0])):
        rows = state.draft_rows[product.id]
        try:
            catalog.publish_product(run.tenant_id, product.id, ledger_key=f"{run.id}:{rows[0]}")
            outcome.went_live.append({"row_ids": rows, "product_id": product.id})
        except catalog.ProductNotPublishable as refused:
            outcome.not_published.append({"row_ids": rows, "reason": ", ".join(sorted({p.rule for p in refused.problems}))})
    for merge in run.merges:
        failures = _apply_merge(run, merge, state)
        if failures:
            outcome.not_published.append({"row_ids": merge.row_ids, "reason": ", ".join(failures)})
        else:
            outcome.merges_applied += len(merge.row_ids)

    run.publish_outcome = outcome
    final = RunStatus.PARTIALLY_PUBLISHED if outcome.not_published else RunStatus.PUBLISHED
    lifecycle.transition(run, final, reason=f"{len(outcome.went_live)} live, {len(outcome.not_published)} not")
    key = (run.tenant_id, run.supplier.lower())
    store.approved_mappings[key] = ApprovedMapping(tenant_id=run.tenant_id, supplier_key=key[1], mapping=run.mapping,
                                                   from_run_id=run.id, approved_at=datetime.now(timezone.utc))
    return outcome
