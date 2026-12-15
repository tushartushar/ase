# Implementation Plan: Refund Allocation Ladder (Recommend and Kill-Switch Rungs)

**Branch**: `004-refund-allocation-ladder` (to be created from `b42096d`; git is currently on `005-consolidate-refund-processing`) | **Date**: 2026-10-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/004-refund-allocation-ladder/spec.md`, revised after feature 005.

## Summary

The work adds two rungs and a review path to the single refund pipeline that 005 shipped.

- **Rungs.** A `Rung` IntEnum in a new `app/ladder.py` ranks agent (4) > recommend (3) > rules (2) > kill switch (1). `ORDERMASTER_ASSESSOR` selects the configured rung, and an in-memory, downward-only override lowers it.
- **Kill switch.** `process_refund_request` holds every eligible request as `kill_switch` right after eligibility. It stores the raw message and a pattern-screen flag, and consults no assessor or model.
- **Recommend.** The rung runs the pipeline through authorization, then holds the request as `recommendation` with the priced decision.
- **Review path.** New review endpoints let a tenant-scoped reviewer approve or reject held entries. Approval reuses 005's internal refund grant, so the transition still happens only in `update_status`, and its execution is serialised by a review lock.
- **Rejection.** A same-key repeat of a rejected request returns 409.

## Technical Context

**Language/Version**: Python 3.14.0 (project `.venv`)

**Primary Dependencies**: FastAPI 0.136.3, pydantic 2.13.4; `anthropic` 0.122.0 optional (agent and recommend rungs)

**Storage**: In-memory only. Entries in `app/resolution/store.py`; the override in `app/ladder.py`

**Testing**: pytest 9.0.3 with pytest-cov 7.1.0 (`--cov=app --cov-branch`); schemathesis 4.24.2 for contract proof

**Target Platform**: Single uvicorn process

**Project Type**: Web service

**Performance Goals**: None new. The kill switch removes the model call. Approval makes no model call, and the review lock is held only for the in-process steps

**Constraints**: Constitution Principles I–VII; 100% branch coverage; the 207 tests at `b42096d` pass, apart from the expectations research R10 changes on purpose

**Scale/Scope**:
- Endpoints: 5 new (3 review, 2 ladder); 1 changed (refund-requests gains 409 and two triggers)
- Contracts: 2 new, 1 changed
- About 7 app files touched

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Pre-research | Post-design | Evidence |
|---|---|---|---|
| I. State machine is the single source of truth | PASS | PASS | Approval executes through `update_status(…, grant=RefundGrant(…))`, the path 005 added. No new code writes order status (research R6) |
| II. Deliberate simplicity | PASS (with approved additions) | PASS | No database, authentication, jobs or integrations. The unauthenticated reviewer and override endpoints move money or change refund behaviour. The user approved this explicitly (spec Assumptions, 2026-10-10). New primitives: one stdlib lock for reviews and one for the override |
| III. Test-first, full branch coverage | PASS | PASS (planned) | Baseline 100% (research). Every new branch gets a TestClient happy-path and failure-path test |
| IV. The 422 contract is immutable | PASS | PASS | Invalid transitions still return 422 unchanged. A rejected replay uses 409, which is not an invalid transition (research R5) |
| V. Storage stays thin | PASS | PASS | Entries gain four optional fields. Decisions replace the entry in the existing list. The override is one module variable, not an order-store abstraction (research R1, R7) |
| VI. External contracts are binding | PASS | PASS | The refund-requests contract is changed in the same change. The review and ladder contracts are new (research R9) |
| VII. Contract proof by schema fuzzing | PASS | PASS (planned) | Seeded in-process fuzz tests for all three contracts, with all checks enabled (research R9) |

The gate passes. Nothing needs a Complexity Tracking entry.

## Project Structure

### Documentation (this feature)

```text
specs/004-refund-allocation-ladder/
├── spec.md, spec.pre-005.md
├── plan.md               # this file
├── research.md           # baseline + R1–R11
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── refund-requests.openapi.yaml   # 1.1.0 (changed)
│   ├── review.openapi.yaml            # new
│   └── ladder.openapi.yaml            # new
├── checklists/requirements.md
└── tasks.md              # /speckit-tasks
```

### Source Code

```text
api/
├── refund-requests.openapi.yaml   # REPLACE with contracts/ copy (1.1.0)
├── review.openapi.yaml            # ADD
└── ladder.openapi.yaml            # ADD

app/
├── ladder.py                      # ADD: Rung, configured_rung, active_rung, set_override, report
├── ladder_router.py               # ADD: GET /ladder, PUT /ladder/override
├── review_router.py               # ADD: GET /review-entries, POST …/approve, POST …/reject
├── refund_policy.py               # EDIT: get_assessor maps the active rung to an assessor
├── refund_assessors.py            # EDIT: call_model returns "" when no credential is set (research R14)
├── refund_router.py               # EDIT: "rejected" outcome → 409
├── main.py                        # EDIT: include the two new routers
└── resolution/
    ├── models.py                  # EDIT: Recommendation, ReviewerDecision; entry fields; 2 triggers
    ├── escalation.py              # EDIT: new triggers; accept rung/recommendation/suspected_injection
    └── service.py                 # EDIT: rung branches, rejected replay, approve_entry, reject_entry

app/tests/
├── test_ladder.py                 # ADD: enum, config mapping, override moves (6 down, 6 up)
├── test_kill_switch.py            # ADD
├── test_recommend.py              # ADD (incl. SC-003 equality)
├── test_review.py                 # ADD: list/approve/reject, tenancy, idempotency, refusals, concurrency
├── test_review_contract.py        # ADD
├── test_ladder_contract.py        # ADD
├── test_refund_requests_contract.py  # EDIT: off-mode success includes kill_switch; add a 409 case seed
├── test_refund_modes.py, test_refund_requests_replay.py  # EDIT per research R10
├── test_agent_assessor.py         # EDIT: missing-credential test (research R14)
├── test_ladder_router.py, test_review_concurrency.py  # ADD (tasks T022, T011)
└── refund_helpers.py              # EDIT: helpers for seeding entries and resetting the override

README.md, CLAUDE.md               # EDIT (research R11)
```

**Structure Decision**: The pipeline stays in `app/resolution/service.py`, extended with the two rung branches and the review functions. `app/ladder.py` is separate because it holds process configuration, not order or entry data.

## Implementation Order

1. Create the branch, then models and ladder (additive).
2. Kill switch, and update the tests listed in research R10.
3. Review list, approve and reject; the rejected replay (409).
4. Recommend rung.
5. Ladder endpoints and override.
6. Docs, quickstart run, spec verification. Contracts are written with their story (US1: refund-requests and review; US3: ladder), before that story's implementation.

## Risks and What This Plan Does Not Establish

- **The override is per process.** Correct for the one-process deployment; under multiple workers it would reach one worker only (research R1).
- **3 → 2 is permitted by design.** An unauthenticated caller can switch from human review to automatic rule payouts (spec Assumptions, accepted by the user).
- **A kill-switch injection request can be approved.** The flag informs but does not block (clarifications); recorded in spec Edge Cases.
- **Recommend needs a model.** Without a working `ANTHROPIC_API_KEY`, every recommend-rung request is held as `assessment_unusable`. Quickstart row 4n records which case ran.
- **Changed 005 expectations.** `off` and unknown values now hold as `kill_switch`, not `assessment_unusable`. Any external reader of the trigger value sees the change; the contract lists both values.

## Complexity Tracking

None. See Constitution Check.
