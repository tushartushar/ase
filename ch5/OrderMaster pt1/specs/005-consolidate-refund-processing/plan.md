# Implementation Plan: Consolidate Refund Processing

**Branch**: `005-consolidate-refund-processing` | **Date**: 2026-10-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/005-consolidate-refund-processing/spec.md`

## Summary

The work replaces three refund doors (PATCH cancel-with-refund, `POST /orders/{id}/refund`, `POST /orders/{id}/resolution-requests`) with one, `POST /orders/{id}/refund-requests`, backed by one pipeline. The Resolution Agent pipeline from feature 003 becomes that pipeline. Its message-dependent steps become optional, and two steps move earlier: an assessment-usability step now runs ahead of pricing, and reply screening now runs ahead of execution. `update_status` keeps sole control of transitions. It stops making refund decisions and instead records a pre-decided `RefundGrant`, which only internal callers can pass (research R1). The rule-based fallback is removed everywhere, so `off` and unknown modes hold requests for review. The refund record also stores the ground and reply, so replays are exact. A lock inside `update_status` guarantees one refund per order.

## Technical Context

**Language/Version**: Python 3.14.0 (project `.venv`)

**Primary Dependencies**: FastAPI 0.136.3, pydantic 2.13.4, uvicorn 0.49.0; optional `anthropic` 0.122.0 for `agent` mode

**Storage**: The existing in-memory dicts and lists only (`app/store.py`, `app/resolution/store.py`). Nothing new

**Testing**: pytest 9.0.3 with pytest-cov 7.1.0 (`--cov=app --cov-branch`); schemathesis 4.24.2 for contract proof

**Target Platform**: Single uvicorn process (local and teaching use)

**Project Type**: Web service (single FastAPI app)

**Performance Goals**: No new target. The only slow step is the `agent` model call, which keeps its existing 5 s timeout with retries disabled. Eligibility and replay checks now run before that call, so failing and repeated requests make no model call (research R3, R7)

**Constraints**: Constitution Principles I–VII. The suite must reach 100% branch coverage, against a 98% baseline (research B1). Published contracts change only together with their files

**Scale/Scope**:
- Endpoints: 2 removed, 1 added, 1 changed (PATCH)
- Contracts: 2 deleted, 1 added
- About 8 app modules touched and about 9 test files rewritten or updated (research R12)

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Pre-research | Post-design | Evidence |
|---|---|---|---|
| I. State machine is the single source of truth | PASS | PASS | Every transition and every refund record is still written only inside `update_status`. Refunds enter as an internal `Depends(no_refund_grant)` parameter that HTTP cannot set (R1). The new lock lives inside `update_status` (R6). The eligibility pre-check only reads `VALID_TRANSITIONS`, as `bulk_cancel.py` already does (R7) |
| II. Deliberate simplicity | PASS | PASS | No database, authentication, jobs, queues, or external integrations are added. The breaking API changes were approved by the user (spec Clarifications, 2026-10-10). The one new primitive is a stdlib `threading.Lock`, which is not on the "deliberately doesn't have" list and which the spec's exactly-one-refund requirement needs (R6) |
| III. Test-first, full branch coverage | **FAIL at baseline** | PASS (planned) | The baseline is 98% (R B1). This is a pre-existing gap, not one this feature creates. The plan closes it in the same change (R11), and quickstart step 1 makes 100% a completion gate |
| IV. 422 contract is immutable | PASS | PASS | Every refusal uses 422 in FastAPI's standard shape. PATCH cancel of CONFIRMED/SHIPPED was already 422; only the message text changes, to name the new endpoint. `refunded: true` on PENDING was already 422 |
| V. Storage stays thin | PASS | PASS | Two fields are added to `Refund`, one to `HoldAndReviewEntry`, and same-key lookup is a linear scan. No repository or adapter layer is introduced |
| VI. External contracts are binding | PASS | PASS | `api/refund-requests.openapi.yaml` is added, and `api/refund.openapi.yaml` and `api/resolution.openapi.yaml` are removed, all in the same change (R10). CLAUDE.md's contract examples are updated too (R13) |
| VII. Contract proof by schema fuzzing | **Weak at baseline** | PASS (planned) | The baseline fuzz runs never reached a 200 or 202 (R B2). The new in-process fuzz test seeds an order so the success shapes are actually checked (R10). Hand-written tests cover pipeline logic only |

The gate passes. The one FAIL is pre-existing and is fixed in this plan, so it needs no Complexity Tracking entry.

## Project Structure

### Documentation (this feature)

```text
specs/005-consolidate-refund-processing/
├── spec.md
├── plan.md              # this file
├── research.md          # Phase 0: baseline + decisions R1–R13
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
├── contracts/
│   └── refund-requests.openapi.yaml
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks; not created here)
```

### Source Code (repository root)

```text
api/
├── refund-requests.openapi.yaml   # ADD (copy of contracts/refund-requests.openapi.yaml)
├── refund.openapi.yaml            # DELETE
└── resolution.openapi.yaml        # DELETE

app/
├── main.py                        # EDIT: include refund_router, drop resolution_router
├── models.py                      # EDIT: Refund +ground +reply; add RefundGrant, RefundRequestBody;
│                                  #       UpdateStatusRequest drops reason/idempotency_key;
│                                  #       drop RefundRequest, RefundResponse
├── order_router.py                # EDIT: update_status takes grant, rejects refunded:true, lock;
│                                  #       shared 422 message helper; delete refund_order
├── refund_policy.py               # EDIT: get_assessor fails closed on unknown mode
├── refund_router.py               # ADD: POST /orders/{order_id}/refund-requests
├── resolution_router.py           # DELETE
├── bulk_cancel.py                 # unchanged
└── resolution/
    ├── service.py                 # EDIT: resolve → process_refund_request; pipeline per R3
    ├── models.py                  # EDIT: HoldAndReviewEntry trigger + idempotency_key
    ├── escalation.py              # EDIT: accept idempotency_key; new trigger in Literal
    └── (others unchanged)

app/tests/
├── test_refund_requests_contract.py   # ADD (R10)
├── test_refund_requests.py            # ADD: pipeline, replay, modes, concurrency (quickstart §4)
├── test_refund_contract.py            # DELETE
├── test_refund_endpoints.py           # REWRITE or fold into test_refund_requests.py
├── test_resolution_endpoint.py        # REWRITE against /refund-requests
├── test_order_router.py               # EDIT refund-related tests (R12)
├── test_agent_assessor.py, test_refund_policy.py  # extend or ADD for coverage gaps (R11)
└── test_resolution_*.py               # update call sites (R12)

CLAUDE.md                              # EDIT: contract example filenames (R13)
README.md                              # EDIT: replace the four refund sections listed in R13
```

**Structure Decision**: This stays one FastAPI service with the existing layout. The pipeline remains in `app/resolution/service.py`, which already imports every component it needs. Only the router file and the function name change (R2).

## Implementation Order

Each step leaves the suite green.

1. **Coverage baseline.** Add the tests that close the existing gaps (R11) and confirm 100%. Doing this first means any later coverage drop belongs to this feature.
2. **Models.** Add `RefundGrant` and the `Refund` fields. Extend `HoldAndReviewEntry`. These are purely additive.
3. **`update_status`.** Add the grant parameter, the lock, the `refunded: true` refusal, and the shared message helper. Remove the assess/verify/fallback block. Update the existing tests that relied on PATCH refunds.
4. **Pipeline.** Implement `process_refund_request` per R3, including R4, R5, R8 and R9.
5. **Router and contract.** Add `refund_router.py` and `api/refund-requests.openapi.yaml`. Delete `refund_order`, `resolution_router.py`, and the two old contracts and their tests. Add `test_refund_requests_contract.py`.
6. **Concurrency test**, then the CLAUDE.md and README updates, then the full quickstart run.

## Risks and what this plan does not establish

- **Fuzz depth.** The seeded in-process fuzz reaches 200 and 202 through schemathesis's examples and coverage phases. Random generation will still mostly miss the seeded ID. Whether `--checks all` passes on the success shapes is known only once the test runs (R10).
- **Message-less output screening** compares the reply against an empty history (R8). This is safe while message-less replies contain only template text and fixed assessor reasoning. It is not safe if a future change adds model text to them.
- **Breaking change scope.** Every caller of features 001, 002 and 003 must migrate. A grep found no code in this repository that calls the removed routes from outside `app/tests/`. README.md documents them and is updated (R13). External callers are unknown and are not covered by any check here.
- **Feature 004** becomes stale once this lands (spec Assumptions). Nothing here updates it.

## Complexity Tracking

No unjustified violations. See the Constitution Check: the Principle III failure is pre-existing and is fixed here.
