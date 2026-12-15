"""The host's exit check (FR-019, FR-020, FR-033). The agent can ask for it
with finish, and has no other way to move its run to review."""

from __future__ import annotations

from collections import Counter

from app.catalog import service as catalog
from app.imports.models import ExitCheckResult, ImportRun, Problem, Rung
from app.imports.pricing import price_for
from app.imports.sandbox import compute, unaccounted
from app.imports.trajectory import record


def _rows_with(state, prefix: str) -> list[str]:
    return [r for r in state.rows if any(c.startswith(prefix) for c in state.row_problems.get(r, []))]


def check(run: ImportRun) -> ExitCheckResult:
    problems: list[Problem] = []
    recommend = Rung.RECOMMEND == run.rung

    if run.mapping is None:
        problems.append(Problem(code="no_mapping", detail="declare a column mapping with set_mapping"))
    if run.rule is None:
        problems.append(Problem(code="no_rule", detail="declare a pricing rule with set_pricing"))

    state = compute(run)
    if run.mapping is not None and run.rule is not None:
        counts = Counter(state.drafted_rows + state.merged_rows + [e.row_id for e in state.exceptions])
        twice = [r for r in state.rows if counts[r] > 1]
        if twice:
            problems.append(Problem(code="rows_accounted_twice", row_ids=twice))

        no_pricing = _rows_with(state, "no_pricing_for_type")
        if no_pricing:
            types = sorted({state.parsed[r].product_type for r in no_pricing})
            problems.append(Problem(code="no_pricing_for_type", row_ids=no_pricing,
                                    detail=f"no rule entry or fallback for: {', '.join(types)}"))

        missing = [r for r in unaccounted(state) if r not in no_pricing]
        if missing:
            problems.append(Problem(code="unaccounted_rows", row_ids=missing,
                                    detail="draft, merge or mark each of these rows as an exception"))

        merged = set(state.merged_rows)
        bad_merges = [r for r in state.rows if r in merged and state.row_problems.get(r)]
        if bad_merges:
            problems.append(Problem(code="merge_invalid", row_ids=bad_merges))

        if not recommend:
            invalid = [r for r in _rows_with(state, "draft_invalid") if r not in merged]
            if invalid:
                problems.append(Problem(code="draft_invalid", row_ids=invalid))
            mismatched = _price_mismatches(run, state)
            if mismatched:
                problems.append(Problem(code="price_mismatch", row_ids=mismatched))

    # "Every exception has a reason code" (FR-019) holds by construction:
    # RowException.reason_code is a required Literal, so mark_exception refuses
    # a call without one before it reaches the run.
    if run.pending_question:
        problems.append(Problem(code="question_pending", detail=run.pending_question))

    result = ExitCheckResult(passed=not problems, problems=problems)
    run.last_exit_check = result
    record(run, "exit_check", passed=result.passed, problems=[p.model_dump() for p in problems])
    return result


def _price_mismatches(run: ImportRun, state) -> list[str]:
    """Recompute each stored draft's price from the rule, independently of the sandbox."""
    by_sku = {state.parsed[r].sku: r for rows in state.draft_rows.values() for r in rows}
    mismatched = []
    for product in catalog.batch(run.id):
        for v in product.variants:
            row_id = by_sku.get(v.sku)
            if row_id is None:
                continue
            row = state.parsed[row_id]  # only priced rows have drafts, so pricing cannot fail here
            if price_for(row.cost, row.product_type, run.rule, row.map_price) != v.price:
                mismatched.append(row_id)
    return mismatched
