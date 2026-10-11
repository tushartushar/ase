# Research: Consolidate Refund Processing

**Feature**: [spec.md](spec.md) | **Date**: 2026-10-10 | **Code baseline**: commit `8c0169e`, working tree clean under `app/` and `api/`

## Baseline measurements

The numbers below were measured before any design work, so the plan can be checked against them.

| Measurement | Command | Result |
|---|---|---|
| Test suite | `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider` | 120 passed, 0 failed, 1 warning |
| Branch coverage, all of `app/` | same | 98% total. Gaps: `app/refund_assessors.py` 69% (lines 21, 27–30, 106→108, 118–142), `app/refund_policy.py` 82% (lines 53–55, 58–60, 76), `app/tests/test_resolution_extraction.py` 97% (line 103) |
| Contract fuzzing | `PATH=.venv/bin:$PATH ./scripts/fuzz_contracts.sh` | `refund.openapi.yaml` 115 cases passed (seed 104051064047303553759637902641325367945). `resolution.openapi.yaml` 130 cases passed (seed 322727999313317945206376573982441600554). Both runs warned "operation repeatedly returned 404 Not Found" and "mostly rejected generated data". |

Environment: Python 3.14.0, fastapi 0.136.3, pydantic 2.13.4, starlette 1.2.1, pytest 9.0.3, pytest-cov 7.1.0, schemathesis 4.24.2, hypothesis 6.161.5, anthropic 0.122.0.

Two of these results are pre-existing defects that this feature has to deal with, because it touches the affected modules.

- **B1. Principle III is not met today.** Branch coverage is 98%, not 100%. Both `refund_policy.py` and `refund_assessors.py` are rewritten or edited by this feature, so the plan brings `app/` back to 100% (see R11).
- **B2. The Principle VII proof has never reached a success response.** In both fuzz runs every generated order ID was unknown, so every case ended in 404 or 422. Neither contract's 200 or 202 response schema has ever been checked by fuzzing. The new contract's fuzz test must seed orders (see R10).

## R1. How the refund endpoint cancels through `update_status` without a public refund flag

**Decision**: `update_status` stays the PATCH route handler and the only place a transition happens. It gains one parameter, `grant: Optional[RefundGrant] = Depends(no_refund_grant)`. `no_refund_grant()` takes no arguments and always returns `None`. HTTP callers therefore can never supply a grant, and the parameter does not appear in the OpenAPI schema. The refund service calls `update_status(order_id, UpdateStatusRequest(status=CANCELLED), grant=RefundGrant(...))` directly. When a grant is present and the transition is CONFIRMED/SHIPPED → CANCELLED, `update_status` writes the refund record from the grant. `update_status` no longer assesses, verifies, or prices anything.

`UpdateStatusRequest.refunded` stays in the model only so it can be detected and refused (spec FR-004, Clarification Q2 of the clarify session). If the field were removed, pydantic would ignore it and a PENDING cancel carrying `refunded: true` would silently succeed.

**Rationale**: This is the same idiom the code already uses for `assess: RefundAssessor = Depends(get_assessor)`, so it adds no new pattern. Principle I stays literally true: the transition and the refund record are both written inside `update_status`. The refund decision itself moves out of the state machine into the refund service. The state machine records a decision; it does not make one.

**Alternatives considered**:
- *Split into a public `patch_status` route and a private `update_status` function.* Rejected. It works, but the constitution and CLAUDE.md name `update_status` as the route-level enforcement point, and renaming the route handler invites the misreading that a second transition path exists.
- *A private module-level function `_cancel_with_refund` called by the service.* Rejected. It is a second place that writes `status`, which Principle I forbids.
- *Keep `refunded` public but require a secret header.* Rejected. It is authentication in disguise (Principle II), and it keeps two refund doors.

## R2. Where the consolidated pipeline lives

**Decision**:
- Rename `app/resolution/service.py`'s `resolve` to `process_refund_request` and keep it in that module. It becomes the one refund pipeline.
- Replace `app/resolution_router.py` with `app/refund_router.py`, which exposes `POST /orders/{order_id}/refund-requests`.
- Delete `refund_order` from `app/order_router.py`.
- Keep `app/refund_policy.py` as the home of pricing (`compute_amount`), verification (`verify`, `Rejection`), and mode selection (`get_assessor`). Keep `app/refund_assessors.py` unchanged apart from coverage tests.

**Rationale**: The resolution package already holds every guardrail, extraction, retrieval, tenancy, and escalation component that the pipeline needs. Moving the pipeline elsewhere would mean only import churn. Keeping the package name `resolution` avoids renaming 15 test files for no behavioural gain.

**Alternatives considered**: a new `app/refunds/` package. Rejected as a rename with no behavioural effect, and against Principle II's preference for small diffs.

## R3. Pipeline order

**Decision**: `process_refund_request(order_id, tenant_id, message, caption, idempotency_key)` runs these steps in order. Every step that can hold a request runs before step 14, which is the only step that writes.

| # | Step | Outcome on failure |
|---|------|--------------------|
| 1 | Tenant-scoped lookup (`tenancy.get_order_for_tenant`) | 404 (`OrderNotVisible`) |
| 2 | Refunded-order replay. If `order.refund` is set, return the stored response | — |
| 3 | Same-key replay. If a held entry for (order, key) exists, return it | — |
| 4 | Eligibility. Status must be CONFIRMED or SHIPPED, and the total at least 0.01 | 422 with the existing messages, or the below-0.01 message (R7) |
| 5 | Input screening (message present only) | held: `input_guardrail` |
| 6 | Claim extraction and plan commit (message present only) | — |
| 7 | Policy retrieval (message present only) | held: `low_confidence_retrieval` |
| 8 | History retrieval (message present only; otherwise empty list) | — |
| 9 | Assessment through the mode's assessor | — |
| 10 | Usability. `assessed` is false, ground is NO_GROUND, or `verify` raises | held: `assessment_unusable` |
| 11 | Pricing (`compute_amount`) and decision validation (`validate_decision`) | held: `schema_guardrail` |
| 12 | Tenant authorization and amount bound (`authorize_refund`, `validate_refund_amount`) | held: `authorization` |
| 13 | Reply composition and output screening | held: `output_guardrail` |
| 14 | Execution via `update_status(..., grant=...)` | concurrent loser: R6 |

**Rationale**: Steps 2 and 3 run before eligibility (step 4) because both replay an earlier outcome. A refunded order is CANCELLED, and a held order may since have moved to DELIVERED, so the eligibility check would otherwise turn either replay into a 422 (FR-008, FR-008a). Step 2 comes before step 3, so a held entry for an order that another request has since refunded is answered with that refund. FR-008 requires this: "whatever replay key it carries". Step 13 moving ahead of step 14 is the fix for spec finding 9 (Clarification: option B).

## R4. "Unusable assessment" and the remaining role of `validate_decision`

**Decision**: Step 10 calls `verify(assessment, order)` and also treats `ground == NO_GROUND` as unusable. All three conditions (missing, unverifiable, no ground) map to the one new trigger `assessment_unusable`. `validate_decision` stays in step 11 unchanged. Its `verify` call is now guaranteed to pass, so in practice it fails only on `amount > total`. It is kept as the defence-in-depth check that spec FR-014 requires.

**Rationale**: Without this step, a `verify` failure would be reported as `schema_guardrail` (today's E3 behaviour), and NO_GROUND would pass all checks and execute at 0%. That is finding 3.

**Alternatives considered**: Removing `verify` from `validate_decision` because it is now redundant. Rejected, because FR-014 keeps feature 003's defence-in-depth checks.

## R5. Mode resolution

**Decision**: `get_assessor()` reads `ORDERMASTER_ASSESSOR` on each request (as today).

| Value | Assessor |
|---|---|
| unset | `rule_based_assessor` (today's default) |
| `rules` | `rule_based_assessor` |
| `agent` | `agent_assessor` |
| `off` | `no_assessor`. Every request is held as `assessment_unusable` |
| anything else | `no_assessor`. This fails closed (spec FR-009); today it silently falls through to rules |

**Rationale**: `off` and unknown values both become "hold everything" with no new code. The usability step already holds an assessment with `assessed=False`. Removing the rule-based fallback from `update_status` is what makes `off` mean off (finding 2).

## R6. Concurrency: exactly one refund per order

**Decision**: Add a module-level `threading.Lock` in `app/order_router.py`. `update_status` holds it from the moment it reads the order until it writes the result back. In the refund service, a concurrent request that loses the race gets the existing 422 (CANCELLED is terminal). The service catches that `HTTPException`, re-reads the order, and returns the step 2 replay response if `order.refund` is now set. Otherwise it re-raises.

**Rationale**: FastAPI runs `def` endpoints in a thread pool, so two requests for the same order can interleave. Today `update_status` reads, checks, and writes without a lock, so two concurrent cancellations can both pass the check. The second then overwrites the first refund record, and both callers are told they received a refund. A lock around the read-check-write section inside the single transition point fixes this for every caller, including PATCH, and the critical section contains no model call. A process-local lock fits the single-process, in-memory design (Principle V).

**Alternatives considered**:
- *A per-order lock dictionary.* Rejected. The critical section is microseconds long, so one lock costs nothing measurable, and a dictionary of locks needs cleanup.
- *Holding a lock across the whole pipeline, model call included.* Rejected. It would serialise every refund behind a call that can take up to 5 s.
- *No lock, documenting the race.* Rejected. The spec's edge cases and SC-004 require exactly one refund.

**What this does not establish**: The lock protects one process. Running uvicorn with `--workers > 1` would give each worker its own store anyway, which the project's design already rules out.

## R7. Eligibility errors before the decision component runs

**Decision**: Step 3 raises the same 422 messages `update_status` raises today: "Cannot refund a PENDING order — no payment has been captured yet." for PENDING, and the standard "Cannot transition from X to CANCELLED…" text for DELIVERED and for CANCELLED without a refund. The message strings move into one helper in `order_router.py`, which both `update_status` and the service use, so the wording cannot drift.

Eligibility also refuses a CONFIRMED or SHIPPED order whose total is below 0.01, with 422 and the detail "Cannot refund an order whose total is below 0.01." This was the user's choice on 2026-10-10. The threshold is 0.01, not 0, because `compute_amount` rounds to cents: with the 0.80 change-of-mind factor, any total below 0.00625 prices to 0.00, which `RefundGrant` (amount > 0) would reject with an unhandled 500. Any total of at least 0.01 prices to at least 0.01 for every refundable ground. Such orders cannot be cancelled after this feature; spec Assumptions records that limitation.

The total is a computed property, so this check reads the order and writes nothing. It is not a transition, and adds no new path around `update_status`.

**Rationale**: Today E3 calls the model and then hits the state machine's 422. Checking first saves a model call and meets spec US1 scenario 5 ("the decision component is not consulted"). Reading `VALID_TRANSITIONS` without writing is not a transition, and `bulk_cancel.py` already does the same.

## R8. Requests without a message

**Decision**: Steps 5–8 are skipped and the history list is empty. The assessor receives `reason=None`. `rule_based_assessor` ignores the reason, so the request is refunded under `rules`. `agent_assessor` returns `RefundAssessment.none("No reason supplied.")` without calling the model, so the request is held as `assessment_unusable` under `agent`.

**Residual risk recorded**: Output screening (step 13) checks the reply against the customer's other orders. With no message, the history list is empty, so the name and ID leak check has nothing to compare against, and only the pattern checks run. The reply in this case is built from the template and the assessor's fixed reasoning text, with no customer text and no model output, so there is nothing that could carry another customer's data into it. If a future composer or assessor adds model-generated text to message-less requests, this needs revisiting.

## R9. Reply before execution

**Decision**: `ReplyComposer` keeps its signature `(order, decision) -> str`. The reply is built from the `DecisionObject` (ground, amount, reasoning) before any refund ID exists. The response carries `refund_id` as its own field. The template's wording ("issued a refund of …") is accurate because the reply is returned only after step 14 succeeds; if step 14 fails, the reply is discarded (spec edge case).

## R10. The new contract and how fuzzing reaches success responses

**Decision**:
- `api/refund-requests.openapi.yaml` is the only refund contract. `api/refund.openapi.yaml` and `api/resolution.openapi.yaml` are deleted in the same change.
- The contract declares `example` values for the `id` path parameter (`fuzz-order-1`) and the `X-Tenant-Id` header (`fuzz-tenant`).
- A new in-process test, `app/tests/test_refund_requests_contract.py`, follows the existing `test_refund_contract.py` pattern. It resets `app.store.orders` and `app.resolution.store.hold_and_review` before every generated case, then seeds one SHIPPED order with that ID and tenant. This gives schemathesis's examples and coverage phases cases that reach 200 and 202.
- The tenant header is declared with `pattern: '\S'` as well as `minLength: 1`. The API strips whitespace and rejects blank headers, and the current contract's `minLength: 1` alone accepts `"   "`. That accounts for part of the "mostly rejected generated data" warning.
- `scripts/fuzz_contracts.sh` keeps fuzzing every `api/*.openapi.yaml` against a live server. Against an empty store it will still mostly see 404 and 422. The in-process test is the one that proves the 200 and 202 shapes.

**Rationale**: Principle VII requires schema fuzzing as the proof. B2 shows that the current proof never checks a success body. Seeding test data does not count as hand-written assertions. The fuzzer still generates every request and checks every response against the contract.

**What this does not establish**: Schemathesis's random generation phase will mostly produce IDs other than the seeded one, so most generated cases still return 404. Only the examples and coverage phases reliably reach the seeded order. Whether `--checks all` passes with a seeded order is checked when the feature is implemented. It cannot be confirmed from this plan.

## R11. Restoring 100% branch coverage

**Decision**: Feature tests cover every branch of the new pipeline. In addition, these existing gaps are closed:
- `get_assessor`'s `agent`, `off`, and unknown branches (refund_policy lines 53–60)
- `verify`'s `evidence_not_on_order` branch (line 76)
- `no_assessor` and `stub_assessor` bodies, and `agent_assessor`'s parse-failure and success paths (refund_assessors lines 21–30, 106–142), using the existing `_FakeClient` pattern from `test_agent_assessor.py`
- `test_resolution_extraction.py` line 103

The completion gate is `--cov=app --cov-branch` reporting 100% for every file under `app/`.

## R12. Tests removed, rewritten, or kept

| File | Action | Reason |
|---|---|---|
| `test_refund_contract.py` | Delete | Its contract is deleted. Replaced by `test_refund_requests_contract.py` (R10) |
| `test_refund_endpoints.py` | Rewrite against `/refund-requests` | The behaviours it checks (replay, assessor choice, reason reaching the assessor, partial refund) carry over to the new endpoint |
| `test_resolution_endpoint.py` | Rewrite against `/refund-requests` | Same behaviours, new path |
| `test_order_router.py` (cancel-with-refund, refund-endpoint, and `refunded` tests, lines 162–283 and 351–418) | Rewrite | PATCH with `refunded: true` now returns 422 (FR-004). Refund success cases move to the new endpoint's tests |
| `test_resolution_service.py`, `test_resolution_guardrails.py`, `test_resolution_hold_and_review.py`, `test_resolution_authorization.py`, `test_resolution_planner.py` | Update call sites (`resolve` → `process_refund_request`) | The output-guardrail test (line 173) also asserts the order is unchanged and `refund is None` (spec Assumptions) |
| All other test files | Keep | Not affected |

## R13. Documents that must change with the code

`CLAUDE.md` names `api/refund.openapi.yaml` and `api/resolution.openapi.yaml` as examples of published contracts. The constitution's Governance section requires CLAUDE.md to stay consistent, so the example becomes `api/refund-requests.openapi.yaml` in the same change. The constitution itself names no contract file and needs no amendment.

`README.md` was corrected on 2026-10-10 to describe the pre-feature behaviour, which was checked against the running app on commit `8c0169e`. When this feature is implemented, these README sections are replaced in the same change:
- "Cancel with refund": PATCH with `refunded: true` now returns 422.
- "Refund an order (dedicated endpoint)" and "Customer resolution request": both become a single `POST /orders/<id>/refund-requests` section.
- "Refund modes": `off` and unknown values hold every request.
- The "Known defects" note is removed, because findings 9 and 10 are fixed.

**Open item outside this feature**: CLAUDE.md and constitution Principle IV both say an invalid transition returns "FastAPI's standard validation error shape". The running app returns `{"detail": "<string>"}` from `HTTPException`. Only malformed requests return the list-shaped validation error. Making the text match the code needs a constitution amendment through `/speckit-constitution`, not an edit to this feature. This feature keeps the existing behaviour. A grep of `app/`, `api/`, `scripts/`, `README.md`, `CLAUDE.md` and `.claude/` found no other references to the removed routes outside files this plan already edits or deletes.
