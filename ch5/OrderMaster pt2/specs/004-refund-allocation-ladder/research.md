# Research: Refund Allocation Ladder

**Feature**: [spec.md](spec.md) | **Date**: 2026-10-10 | **Code baseline**: commit `b42096d` (feature 005 shipped)

## Baseline

| Measurement | Command | Result |
|---|---|---|
| Suite and branch coverage | `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term -p no:cacheprovider` | 207 passed, 0 failed. TOTAL 1944 statements, 0 missed, 168 branches, 0 partial (100%) |
| Git state | `git branch --show-current`, `git status --short` | On `005-consolidate-refund-processing`. `app/` and `api/` are clean. `specs/004-refund-allocation-ladder/` is untracked |

The 005 pipeline this feature extends is `process_refund_request` in `app/resolution/service.py`. It runs these steps:

1. tenant lookup
2. refunded-order replay
3. same-key held replay
4. eligibility
5. input screen (only when there is a message)
6. extraction and plan (only when there is a message)
7. policy retrieval (only when there is a message)
8. history (only when there is a message)
9. assessment
10. usability
11. pricing and decision validation
12. authorization
13. reply composition and screening
14. execution through `update_status(…, grant=RefundGrant(…))`

## R1. Rungs and how they are selected

**Decision**: Add a small module `app/ladder.py` holding a `Rung` IntEnum with `KILL_SWITCH = 1`, `RULES = 2`, `RECOMMEND = 3`, `AGENT = 4`. It also holds three functions:

- `configured_rung()` reads `ORDERMASTER_ASSESSOR` on each call. Unset or `rules` gives `RULES`, `agent` gives `AGENT`, `recommend` gives `RECOMMEND`, and `off` or any other value gives `KILL_SWITCH`.
- `active_rung()` returns `min(configured, override)` when an override is set, otherwise the configured rung.
- `set_override(rung)` sets the override, or raises when the request moves upward.

The override is a module-level `Optional[Rung]` guarded by a `threading.Lock`.

`get_assessor()` in `app/refund_policy.py` maps the *active* rung to an assessor: `AGENT` and `RECOMMEND` get `agent_assessor`, `RULES` gets `rule_based_assessor`, and `KILL_SWITCH` gets `no_assessor` (which the pipeline never calls on that rung).

**Rationale**: It keeps the one environment variable operators already use (005 README, "Refund modes"). `off` keeps the meaning of "nothing automated pays", now with its own trigger. The ordering lives in the IntEnum, so "downward" is plain integer comparison.

**Alternatives considered**:
- *A new `ORDERMASTER_RUNG` variable.* Rejected: two settings that can disagree.
- *Store the override in `app/store.py`.* Rejected: that module holds order data only (Principle V), and the override is process configuration.

**What this does not establish**: Each worker process has its own override. The project runs one process (005 R6), so this is consistent, but under `--workers > 1` an override would reach only one worker.

## R2. Reading the rung once per request

**Decision**: `process_refund_request` reads `active_rung()` once, at entry, and branches on that value. The assessor is still obtained through `get_assessor()`, which reads the active rung again, so existing tests that monkeypatch `service.get_assessor` keep working.

**Rationale and residual race**: An override that lands between the two reads can only lower the rung. The worst mismatch is a request that started on rung 3 (recommend branch) receiving the rules assessor. It is still held as a recommendation and pays nothing. A request that started on rung 2 or 4 and executes after an override to 1 is a request that arrived before the override, which FR-017 permits. No case pays when its starting rung would not.

## R3. Kill-switch branch

**Decision**: After step 4 (eligibility), when the rung is `KILL_SWITCH`, the pipeline runs `screen_input(message + caption)` only to compute a flag, then holds with trigger `kill_switch`. The payload is `{"message", "caption"}` and the entry's `suspected_injection` field is set to the flag. Steps 5–14 do not run.

**Rationale**: Spec FR-003 and the third clarification. `screen_input` is a pure pattern match with no model call (`app/resolution/guardrails.py`), so it consults no "assessor, rule or model".

## R4. Recommend branch

**Decision**: On `RECOMMEND`, steps 1–12 run unchanged. After step 12 passes, the pipeline holds with trigger `recommendation`, setting the entry's `recommendation` to the decision's ground, amount, reasoning and evidence. Step 13 (reply) and step 14 (execution) do not run. Holds before step 12 keep their existing triggers.

**Rationale**: FR-004, FR-006, US2/AC6 (no reply composed). The recommended amount comes from the same `compute_amount` call that rung 4 executes, so SC-003 holds by construction, and a test asserts it.

## R5. Replay of decided entries and the "rejected" outcome

**Decision**: In step 3, when the same-key entry has a `reject` decision, return `RefundOutcome(kind="rejected", review_id=…)`. The router maps it to **HTTP 409** with body `{"status": "rejected", "review_id": …}`. An approved entry never reaches step 3, because the order is refunded and step 2 answers first.

**Rationale**: A rejection is a final outcome, not a success. Reusing 200 would let any client that branches on the status code read it as a refund, and 202 means "still pending". 409 Conflict ("this request conflicts with a decided state") is unused elsewhere in the API. Principle IV fixes 422 only for invalid transitions, so 409 does not collide with it.

**Alternatives considered**: 200 with a `oneOf` body, rejected for the reason above. 422, rejected because it reads as "your request was malformed or the transition is invalid".

## R6. Reviewer actions

**Decision**: Add a new router, `app/review_router.py`, with three endpoints:
- `GET /review-entries` lists the undecided entries of the `X-Tenant-Id` tenant.
- `POST /review-entries/{id}/approve` takes the body `{"ground"?}`. The ground is required unless the entry is a `recommendation`, which defaults to its recommended ground.
- `POST /review-entries/{id}/reject` takes the body `{"reason"}`, at least 1 character.

All three require `X-Tenant-Id`. A missing entry, or another tenant's entry, returns 404 with the same body.

Approval runs in `app/resolution/service.py` as `approve_entry(entry_id, tenant_id, ground)`, under a module-level `_review_lock`, in this order:

1. Find the entry; check its tenant (404).
2. If the entry is already decided: the same decision returns its stored outcome (idempotent); a different decision returns 422.
3. Reject-only triggers (`input_guardrail`, `authorization`) return 422.
4. Resolve the ground (the default, or required). `NO_GROUND` returns 422.
5. Load the order under the entry's tenant (404 if gone). If it is already refunded, return 422; it can then be rejected.
6. `refund_ineligibility_detail` (422), then `verify(RefundAssessment(ground=…))` for ground possibility (422).
7. `compute_amount`, `validate_decision`, `authorize_refund`, `validate_refund_amount` (422 on any failure).
8. Compose the reply with the template composer and run `screen_output` against the tenant's history (422 if blocked).
9. Execute with `update_status(…, grant=RefundGrant(…, idempotency_key=entry.idempotency_key))`. A 422 from the state machine passes through.
10. Record the decision on the entry.

Rejection records the decision under the same lock.

**Rationale**:
- Principle I: the grant path is reused, so no new transition point appears.
- Lock order is always review lock, then transition lock. The refund pipeline never takes the review lock, so the locks cannot deadlock.
- The review lock makes "check undecided, execute, record" atomic, so approve and reject cannot race into "rejected but refunded".
- Approval has no model call, so the lock is held only briefly.

**Alternatives considered**: Putting the decision state on the order. Rejected: an order can have several entries, and the entry is the unit a reviewer decides.

## R7. Updating an entry in the in-memory list

**Decision**: Entries stay in `resolution_store.hold_and_review`. A decision replaces the entry at its index with `entry.model_copy(update={"decision": …})` under the review lock. Lookup by id is a linear scan, matching the existing replay lookup.

**Rationale**: Principle V: no repository layer, and the list stays the single destination (005 FR-011).

## R8. Ladder endpoints

**Decision**: Add a new router, `app/ladder_router.py`:
- `GET /ladder` returns `{"active", "configured", "override"}` with rung names `agent`, `recommend`, `rules`, `kill_switch`; `override` is a name or null.
- `PUT /ladder/override` takes `{"rung": name}`. A move to a lower or equal rung returns 200 with the report; an upward move returns 422 and leaves the state unchanged.

There is no tenant header. The ladder is system-wide (spec Assumptions).

**Rationale**: FR-016 to FR-018. 422 for a refused upward move is consistent with every other refusal in the API.

## R9. Contracts and fuzzing

**Decision**:
- `api/refund-requests.openapi.yaml` gains triggers `recommendation` and `kill_switch`, plus the 409 response.
- New files `api/review.openapi.yaml` and `api/ladder.openapi.yaml`.
- Each gets an in-process schemathesis test that runs all checks, following 005's `test_refund_requests_contract.py`.

The review contract test seeds one SHIPPED order and one held `kill_switch` entry with the id used in the contract's `example`, so approve and reject reach 200. The ladder test resets the override before each case, so cases are independent.

**Rationale**: Principles VI and VII. 005 research B2 showed that fuzzing without seeded data never reaches success responses.

## R10. Tests that change because `off` and unknown modes become the kill switch

Behaviour that 005 tests asserted and this feature changes on purpose (spec Assumptions, "Rung names map onto today's modes"):

| Test | 005 expectation | 004 expectation |
|---|---|---|
| `test_refund_modes.py::test_mode_matrix` rows `off`, `bogus` | 202 `assessment_unusable` | 202 `kill_switch` |
| `test_refund_requests_replay.py` (six tests use `off`) | `assessment_unusable` | `kill_switch` |
| `test_refund_policy.py::test_off_mode_returns_no_assessment`, `test_an_unknown_mode_fails_closed` | `no_assessor` | Unchanged: `get_assessor` on `KILL_SWITCH` still returns `no_assessor` |
| `test_refund_requests_contract.py` off mode | 202 | 202 (trigger value changes, still in the enum) |

## R11. Documents that change

- `README.md`, "Refund modes": add `recommend`, and describe `off` as the kill switch. Add sections for reviewing held requests and for the ladder.
- `CLAUDE.md`: list the new contract files among the examples.

## R12. Deviation found during implementation: 409 for state-dependent refusals

**What happened**: R6 and R8 planned 422 for every refusal. In T018, the review contract fuzz failed schemathesis's `positive_data_acceptance` check. A body-less approve is schema-valid (the contract makes `ground` optional, because `recommendation` entries default it), but for a `kill_switch` entry the API answered 422. The check treats a 422 on schema-valid input as rejecting a valid request; it accepts 2xx, 401, 403, 404, 409 and 5xx.

**Decision**: A refusal that depends on the state of the entry or order, not on the shape of the request, returns **409 Conflict**:
- approve: ground required for this entry kind; reject-only trigger; already rejected; NO_GROUND; ground impossible for the order's status; order already refunded; decision validation failed; reply blocked
- reject: already approved
- ladder: upward override

422 stays for malformed input (missing or blank tenant, unknown ground or rung name, empty reason) and for invalid order transitions (`refund_ineligibility_detail`, and `update_status`'s own 422), which constitution Principle IV fixes.

**Rationale**: The check was not weakened, following the rule set in feature 005 (its task T021: "Do not weaken the check"). 409 also matches HTTP semantics: the request is well formed but conflicts with the current state. Both contracts and the review tests were updated in the same change.

## R13. Deviation found during implementation: 400 for undecodable bodies

**What happened**: In T025 the ladder contract fuzz sent a body of bytes that are not valid UTF-8. Starlette answers **400** "There was an error parsing the body" before FastAPI validation runs, and no contract declared 400. Every endpoint that takes a JSON body behaves the same way; the review and refund-requests fuzzing had simply not generated such a body yet.

**Decision**: Declare `400` on all four body-taking operations: refund-requests POST, review approve and reject, and ladder override. No code change.

## R14. Deviation found during implementation: a missing credential must not escape `call_model`

**What happened**: Quickstart row 4n ran the server on the `recommend` rung with no `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`. The request returned **500**. With no credential, the anthropic SDK raises `TypeError` ("Could not resolve authentication method") while building request headers, before any network call. `call_model` catches only the SDK's `APIError` family, so the `TypeError` escaped. The defect predates this feature: the `agent` rung has had it since 005. It contradicts `call_model`'s documented contract that no vendor exception escapes, and the spec's expectation that a request is held when the model is unavailable.

**Decision**: Before the request, `call_model` checks whether the client has an `api_key` or an `auth_token`. If it has neither, it prints a message and returns `""`, which the assessor treats as an unparseable reply, so the request is held as `assessment_unusable`. `TypeError` is deliberately not caught broadly, so programming errors in the call still surface. The check reads the attributes with `getattr` defaults, so test doubles that lack them are unaffected.

**Test**: `app/tests/test_agent_assessor.py::test_a_missing_credential_returns_an_empty_reply` uses the real SDK with both credential variables removed. It failed with the `TypeError` before the fix and passes after; no network call is made. After the fix, row 4n gave 202 `assessment_unusable`, with no traceback in the server log (validation.md, Final).

**Files**: `app/refund_assessors.py`, `app/tests/test_agent_assessor.py`. Both are now listed in plan.md, Source Code.
