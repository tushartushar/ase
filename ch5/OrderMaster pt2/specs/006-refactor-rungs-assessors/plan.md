# Implementation Plan: Refactor Rungs and Assessors

**Branch**: `006-refactor-rungs-assessors` (to be created from `f877310`; git is on `004-refund-allocation-ladder`) | **Date**: 2026-10-11 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/006-refactor-rungs-assessors/spec.md`

## Summary

Each rung becomes one `RungPolicy` in a new `app/rungs.py`. The policy declares the rung's name, configuration values, assessor, and what it does at the pipeline's two fixed decision points. Hooks return instructions; the pipeline acts on them. `LADDER`, an ordered tuple of policies, becomes the only source of rung order. `app/ladder.py` works on names, and the `Rung` IntEnum is derived from `LADDER` for compatibility. `process_refund_request` reads one policy per request and loses both of its rung `if`s. Held entries store the rung's name; the integer the API returns is derived from it. Assessors are unchanged. No published contract changes, and no observable behaviour changes.

## Technical Context

**Language/Version**: Python 3.14.0 (project `.venv`)

**Primary Dependencies**: FastAPI 0.136.3, pydantic 2.13.4. No new dependency

**Storage**: Unchanged (in memory)

**Testing**: pytest 9.0.3 with pytest-cov 7.1.0; schemathesis 4.24.2 for the unchanged contract proofs

**Target Platform**: Single uvicorn process

**Project Type**: Web service

**Performance Goals**: None. The per-request cost is one extra attribute lookup

**Constraints**:
- No behaviour change (FR-001).
- Assertions in existing tests stay as they are. Only the six set-up lines that patch `get_assessor` may change (SC-001).
- Contracts stay byte-identical (SC-002).
- Coverage stays at 100%.

**Scale/Scope**:
- One new module of about 90 lines.
- `ladder.py` rewritten to work on names, keeping its public functions.
- About 20 lines removed from `service.py`.
- Six test set-up lines changed, and two new test files.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Pre-research | Post-design | Evidence |
|---|---|---|---|
| I. State machine is the single source of truth | PASS | PASS | Refunds are still written only through `update_status`, with a grant. Policies cannot write; they return a `Hold` or `None` (research R2) |
| II. Deliberate simplicity | PASS | PASS | Adds structure only: no database, authentication, jobs, integrations or dependencies. One module replaces logic that was spread across three files |
| III. Test-first, full branch coverage | PASS | PASS (planned) | The 330 existing tests are the safety net. New tests cover each policy and the extensibility claims. Coverage stays at 100% |
| IV. The 422 contract is immutable | PASS | PASS | No status code changes |
| V. Storage stays thin | PASS | PASS | One field on held entries is renamed and now stores a name; no repository or adapter layer |
| VI. External contracts are binding | PASS | PASS | No contract changes; the three hashes are checked (research R9) |
| VII. Contract proof by schema fuzzing | PASS | PASS | The three existing fuzz proofs are re-run unchanged |

The gate passes, and nothing needs a Complexity Tracking entry.

## Project Structure

### Documentation (this feature)

```text
specs/006-refactor-rungs-assessors/
├── spec.md, plan.md, research.md, data-model.md, quickstart.md
├── contracts/rung-policy.md     # internal interface; no HTTP contract changes
├── checklists/requirements.md
└── tasks.md                     # /speckit-tasks
```

### Source Code

```text
app/
├── rungs.py                     # ADD: RungPolicy, Hold, RequestContext, KillSwitch, Rules, Recommend, Agent, LADDER
├── ladder.py                    # REWRITE: name-based over rungs.LADDER; Rung derived; same public functions
├── refund_policy.py             # EDIT: get_assessor(policy=None) -> policy.assessor() or no_assessor()
├── resolution/
│   ├── service.py               # EDIT: one policy per request; two hook calls replace two rung ifs; rung_name on holds
│   ├── models.py                # EDIT: HoldAndReviewEntry.rung_name stored; rung becomes a derived property
│   └── escalation.py            # EDIT: escalate(rung_name=...) replaces rung=
└── review_router.py             # unchanged ("rung": e.rung now reads the property)

app/tests/
├── test_rungs.py                # ADD: each policy's declared fields and hooks, tested on its own
├── test_extensibility.py        # ADD: throwaway assessor and throwaway "shadow" rung (SC-003)
└── 5 files                      # EDIT set-up only: get_assessor patches take *args (research R4)

README.md                        # EDIT: point "Allocation ladder" at app/rungs.py as the place to read or add a rung
```

**Structure Decision**: `app/rungs.py` sits next to `app/ladder.py`. `rungs.py` says *what each rung is*; `ladder.py` says *which rung is active*.

## Implementation Order

Each step keeps the suite green.

1. Create the branch and record the baseline.
2. Add `app/rungs.py` with `test_rungs.py`. Nothing uses it yet, so behaviour cannot change.
3. Rewrite `ladder.py` on top of `LADDER`, keeping its public functions. `test_ladder.py` must pass unchanged.
4. Switch the pipeline to policies and hooks, and change `get_assessor`. Update the six test set-up lines.
5. Change held entries to store `rung_name`, with `rung` as a derived property.
6. Add `test_extensibility.py`.
7. Verify (quickstart sections 1–3), update the README, and run spec verification.

## Risks and What This Plan Does Not Establish

- **`Rung` is generated at import time.** A rung added to `LADDER` later has no `Rung` member. The pipeline, review and ladder endpoints all use names, so this affects only code that still uses `Rung` directly (`test_ladder.py`, by design).
- **API integers would shift on insertion.** This is accepted (Clarification Q2), and the extensibility test demonstrates it.
- **A lazy import inside `HoldAndReviewEntry.rung`** avoids an import cycle. It is one documented line; a cleaner fix would move `position()` out of `ladder.py`, which is not needed now.
- **"Easier to add" is demonstrated, not measured over time.** SC-003 proves it for one assessor and one rung. It does not prove the design covers every future rung: a rung needing a third decision point still edits the pipeline template once.

## Complexity Tracking

None.
