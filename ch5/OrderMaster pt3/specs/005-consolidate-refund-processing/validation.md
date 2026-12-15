# Validation Log: 005-consolidate-refund-processing

Every number here records the commit, the exact command, and the result. Commands run from `src/OrderMaster`.

Test command (TC): `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider`
Fuzz command (FC): `PATH=.venv/bin:$PATH ./scripts/fuzz_contracts.sh`

## Baseline

- Commit: `8c0169e` on branch `005-consolidate-refund-processing` (created from `main` in T001). The working tree had uncommitted doc and spec changes only; there were no `app/` or `api/` changes.
- TC: 120 passed, 0 failed. Total branch coverage 98%. Uncovered: `app/refund_assessors.py` 69% (21, 27-30, 106->108, 118-142), `app/refund_policy.py` 82% (53-55, 58-60, 76), `app/tests/test_resolution_extraction.py` 97% (103). This matches research.md.
- FC: `api/refund.openapi.yaml` 115 generated, 115 passed, seed 198179188058598750548326986482154284604. `api/resolution.openapi.yaml` 130 generated, 130 passed, seed 283566996994366104204631060549491767525. Both runs warned "Schema validation mismatch". The counts match research.md, and the seeds differ because each run draws a new one.

## Coverage restored (T003–T006)

- Commit: `8c0169e`, plus the uncommitted new tests `app/tests/test_refund_policy.py` and `app/tests/test_refund_assessors.py`, and one added test in `app/tests/test_resolution_extraction.py`.
- TC: 146 passed, 0 failed. Branch coverage 100% for every file under `app/` (TOTAL 1642 statements, 0 missed; 122 branches, 0 partial).
- Correction to research R11: `app/refund_policy.py:76` is the `ground_impossible_for_status` raise, not `evidence_not_on_order` (line 73, which was already covered). Both are now tested.
- Hook note: `.claude/hooks/run_related_tests.py` runs a bare `pytest` (system Python 3.13 at `/Library/Frameworks/Python.framework/Versions/3.13/bin/pytest`), which does not have `anthropic`. For `test_resolution_extraction.py` and `test_agent_assessor.py`, the module-level `importorskip` skips everything, pytest exits 5 ("no tests collected"), and the hook reports a blocking error. That is a false failure; the venv run above passes. The hook was left unchanged.

## Foundational checkpoint (T007–T012)

- Commit: `8c0169e` plus uncommitted changes to `app/models.py`, `app/refund_seam.py`, `app/order_router.py`, `app/resolution/models.py`, `app/resolution/escalation.py`, and `app/tests/test_order_router.py`.
- TC: 158 passed, 0 failed, 100% branch coverage for every file under `app/`.
- Race reproduced before the fix. `test_two_concurrent_grants_record_exactly_one_refund` failed without the lock (`assert 1 == 2`: both threads recorded a refund). With the lock it passed 3 of 3 runs (`-k concurrent`, about 2.15 s each, which is the barrier's 2 s timeout).
- Deviation from T010 as written: callers that invoke `update_status` directly without `grant` receive FastAPI's `Depends(no_refund_grant)` marker object, not `None`. The first attempt failed 22 existing tests that way. `update_status` now treats anything that is not a `RefundGrant` as no grant.

## US1 (T013–T025)

- Commit: `8c0169e` plus uncommitted US1 changes. Not yet committed.
- TC: 174 passed, 0 failed. Branch coverage 99% total. The one gap is `app/order_router.py:151-153`, the legacy PATCH rule-fallback. Its only tests were the retired `/refund` tests, and US2 (T028) deletes the code. Every other file is 100%.
- In-process contract proof (`app/tests/test_refund_requests_contract.py`):
  - Runs every registered schemathesis check (`CHECKS.get_all()`), matching `--checks all`. With `call_and_validate()` alone, only the configured defaults run, and those do not include status-code conformance. This was found during T021, and the test was tightened.
  - Responses observed, recorded by wrapping `Case.call_and_validate`: POST → {200, 202, 404, 422}. DELETE, GET, OPTIONS, PATCH, PUT, QUERY, TRACE → 405. The 405s are schemathesis's own probes with methods the contract does not declare, and the 405 is the expected answer. Every POST status is one the contract declares.
  - Rules mode reached 200, and off mode reached 202 (research B2 closed).
- FC (live server, empty store): `api/refund-requests.openapi.yaml` 140 generated, 140 passed, seed 24715614922314782367273079683363696354. It warned "repeatedly returned 404" and "mostly rejected generated data", which is expected with no seeded order (research R10).
- Change found during T024: an assessment citing evidence not on the order is now held as `assessment_unusable` (step 10), where it used to be `schema_guardrail`. This is research R4 as designed. The guardrails test was renamed and its expectation updated.
- Small implementation choice: step 10 runs `verify` before the NO_GROUND check, so an empty assessment is recorded with predicate `no_assessment` rather than `no_ground`.

## US2 (T026–T030)

- Commit: `8c0169e` plus uncommitted US1 and US2 changes.
- TC: 180 passed, 0 failed. TOTAL 1882 statements, 0 missed, 156 branches, 0 partial: 100% for every file under `app/`.
- Red first: the new PATCH tests failed 13 of 52 before T027.
- `update_status` no longer takes `assess` and never prices a refund. The only `Refund(...)` constructor in `app/` is the grant branch.
- Ordering: the `refunded: true` refusal runs right after the 404 check, before transition validation. A DELIVERED or CANCELLED order with `refunded: true` therefore gets the refund-endpoint message rather than the transition message, so a caller sending the flag always learns where refunds now live.
- Removed tests: `test_transition_confirmed_to_cancelled_with_refund`, `test_transition_shipped_to_cancelled_with_refund`, `test_refund_rejected_on_pending_order`, `test_plain_cancel_rejected_on_confirmed_order`, `test_plain_cancel_rejected_on_shipped_order`, `test_refund_rejected_on_delivered_order`, and `test_refund_rejected_on_already_cancelled_order`. Their replacements are `test_cancelling_a_paid_order_points_to_the_refund_endpoint` (2 cases), `test_the_refunded_flag_is_refused_on_every_status` (10 cases), and `test_a_pending_order_cancels_with_the_flag_explicitly_false`. `test_refund_rejected_on_missing_order` (404) is kept.

## US3 (T031–T034)

- Commit: `8c0169e` plus uncommitted US1–US3 changes.
- Red first: 6 failures before T033, exactly the unknown-mode cases (`bogus` in the endpoint matrix with and without a message; `bogus`, `""`, `RULES` and `Agent` in `get_assessor`). The other 12 matrix rows already held, because US1 removed the rule fallback from the pipeline.
- TC: 197 passed, 0 failed. TOTAL 1914 statements, 0 missed, 160 branches, 0 partial: 100%.
- The matrix also asserts how often the model is called: once in `agent` mode with a message, never otherwise (research R8).
- Mode names are case-sensitive. `RULES` and `Agent` fail closed and hold every request. This follows from FR-009 ("any unrecognised mode") and is tested.

## Final (T035–T038)

Commit `8c0169e` plus all uncommitted feature changes on branch `005-consolidate-refund-processing`. `api/` holds only `refund-requests.openapi.yaml`.

**Section 1, suite and coverage.** TC: 197 passed, 0 failed, 1 warning (starlette's httpx deprecation, pre-existing). TOTAL 1914 statements, 0 missed, 160 branches, 0 partial: 100% for every file under `app/`.

**Section 2, contract proof.**
- `.venv/bin/python -m pytest -q -p no:cacheprovider app/tests/test_refund_requests_contract.py --hypothesis-seed=20261010`: 2 passed. Every registered check ran, and the success-response collector found 200 (rules) and 202 (off).
- FC on a live server with an empty store: 140 generated, 140 passed, seed 162967979189411007028790931762189135458.
- Warnings: "repeatedly returned 404" (expected with an empty store, research R10) and "mostly rejected generated data". The second means the API rejects more generated inputs than the schema predicts. It is not a check failure, and its cause was not investigated in this feature. This is left as an open item.

**Section 3, manual walk-through.** Run against `.venv/bin/uvicorn app.main:app --port 8000`, restarted with `ORDERMASTER_ASSESSOR=off` for 3f–3h and `=bogus` for 3i.

| Row | Expected | Observed | Result |
|---|---|---|---|
| 3a | 422, message names refund endpoint, order still SHIPPED | 422 "Refunds are issued only through POST /orders/{id}/refund-requests. …", order SHIPPED | pass |
| 3b | 404, identical to unknown-ID 404 | 404 `{"detail":"Order not found"}` for both | pass |
| 3c | 200 refunded, amount 50.0, ground UNASSESSED, reply; order CANCELLED | 200, amount 50.0, ground UNASSESSED, reply present; order CANCELLED | pass |
| 3d | identical to 3c | byte-identical (`cmp`) | pass |
| 3e | identical to 3c with a different key and with no key | both byte-identical | pass |
| 3f | 202 held `assessment_unusable`, order SHIPPED, no refund | 202 held `assessment_unusable`; order SHIPPED, refund None | pass |
| 3g | same `review_id` as 3f | same `review_id` | pass |
| 3h | new `review_id` | new `review_id` | pass |
| 3i | 202 `assessment_unusable` | 202 `assessment_unusable`; order SHIPPED, refund None | pass |
| 3j | 404 for both removed paths, no refund | 404, 404 | pass |

**README (T036).** Every example run against the same server returned its documented status: PATCH cancel of a CONFIRMED order 422; PATCH `refunded: true` 422; PATCH cancel of a PENDING order 200; the refund-request example 200 refunded; a repeat 200 identical; wrong tenant 404; PENDING order 422; bulk-cancel 200; health 200.

## Spec verification (T039)

`spec-verifier` agent, read-only, run against the working tree after T038. It ran the suite itself (197 passed). Verdict: no functional defect, and two items PARTIAL, both missing tests rather than wrong code:

| Item | Verifier's finding | Fix |
|---|---|---|
| FR-003 / FR-014 | No test showed a message-less request being *held* by output screening or authorization (the code runs those checks unconditionally) | Added `test_without_a_message_the_reply_is_still_screened_before_any_money_moves`, `test_without_a_message_authorization_still_runs`, `test_without_a_message_decision_validation_still_runs` |
| SC-002 | NOT_RECEIVED and WRONG_ITEM never priced end to end | `test_the_amount_follows_the_assessed_ground` now covers all five refundable grounds |

After the fixes: TC 203 passed, 0 failed, TOTAL 1931 statements, 0 missed, 160 branches, 0 partial (100%). The new tests passed on first run, which is what the verifier predicted: the behaviour was already correct.

Open items that were not fixed:
- Schemathesis's "mostly rejected generated data" warning (see Final).
- The CLAUDE.md and constitution wording on the 422 response shape (research R13), which needs `/speckit-constitution`.
- Feature 004's spec is now stale against the removed endpoints (spec Assumptions).

## Convergence (T040–T041)

`/speckit-converge` found two LOW `partial` gaps (SC-002, FR-009) and appended them as Phase 7.

- **T040.** `test_mode_matrix` gained an order-status column and four `agent`-mode rows sent through the endpoint: NOT_RECEIVED → 200, 50.0; WRONG_ITEM → 200, 50.0; DAMAGED citing `"gadget"` → 202 `assessment_unusable`; NOT_RECEIVED on a CONFIRMED order → 202 `assessment_unusable`. Test IDs are now readable (for example `agent-CONFIRMED-message-NOT_RECEIVED-202-assessment_unusable`). The new rows passed on first run, as expected for a coverage gap with correct behaviour.
- **T041.** The `agent` row of README's "Refund modes" table now lists all five held cases. Each one corresponds to a passing matrix row.
- TC: 207 passed, 0 failed. TOTAL 1944 statements, 0 missed, 168 branches, 0 partial: 100%. Commit `8c0169e` plus uncommitted feature changes.

## Retired tests

| Retired test | Replacement |
|---|---|
| `test_refund_endpoints.py::test_the_endpoint_issues_a_refund` | `test_refund_requests.py::test_rules_mode_refunds_in_full_with_or_without_a_message` |
| `…::test_a_replayed_key_returns_the_original_refund` | `test_refund_requests_replay.py::test_a_refunded_order_replays_its_original_response_whatever_the_key[K1]` |
| `…::test_a_replay_does_not_consult_the_assessor` | same, with the `replays_never_assess` fixture |
| `…::test_a_different_key_on_a_cancelled_order_is_refused` | Behaviour changed by FR-008: a different key now returns the original refund. `…whatever_the_key[K2]` |
| `…::test_the_endpoint_honours_the_selected_assessor` | `test_refund_requests.py::test_the_amount_follows_the_assessed_ground` |
| `…::test_the_reason_reaches_the_assessor` | `…::test_the_assessor_sees_the_structured_claim_and_not_the_raw_message`, `…::test_without_a_message_the_assessor_receives_no_reason` |
| `…::test_omitting_the_body_still_works` | Behaviour changed by FR-005: an empty assessment is held, not refunded in full. `…::test_a_missing_assessment_is_held`. A body-less request under `rules` is still refunded: `…::test_rules_mode_refunds_in_full_with_or_without_a_message[None-…]` |
| `…::test_a_partial_refund_is_now_reachable_through_the_endpoint` | `…::test_the_amount_follows_the_assessed_ground[CHANGED_MIND-40.0]` |
| `…::test_reason_survives_on_the_patch_path` | Replaced by US2 (PATCH no longer refunds) |
| `…::test_bulk_cancel_still_works_without_passing_an_assessor` | `test_order_router.py::test_bulk_cancel_*` (unchanged) |
| `…::test_update_status_can_be_called_directly_when_given_an_assessor` | `test_order_router.py::test_a_grant_records_the_refund_it_carries` (the `assess` parameter goes in US2) |
| `test_resolution_endpoint.py::test_ordinary_request_resolves_with_a_refund` | `test_refund_requests.py::test_rules_mode_refunds_in_full_with_or_without_a_message` |
| `…::test_embedded_instruction_only_touches_the_targeted_order` | `…::test_an_embedded_instruction_touches_no_order` |
| `…::test_cross_tenant_request_returns_404`, `…::test_missing_order_returns_the_same_404_as_cross_tenant` | `…::test_another_tenants_order_looks_exactly_like_a_missing_one` |
| `…::test_blank_tenant_header_is_rejected_with_422`, `…::test_empty_message_is_rejected_with_422` | `…::test_malformed_requests_are_refused` |
| `…::test_caption_is_included_alongside_the_message` | `…::test_a_caption_is_read_alongside_the_message` |
| `test_order_router.py::test_refund_endpoint_issues_refund_on_confirmed_order` / `…_on_shipped_order` | `test_refund_requests.py::test_rules_mode_refunds_in_full_with_or_without_a_message` (now parametrized over CONFIRMED and SHIPPED) |
| `…::test_refund_endpoint_replay_same_key_returns_original_result` | `test_refund_requests_replay.py::…whatever_the_key[K1]` |
| `…::test_refund_endpoint_rejected_on_pending_order` / `…_on_delivered_order` | `test_refund_requests.py::test_an_ineligible_order_is_refused_without_consulting_the_assessor` |
| `…::test_refund_endpoint_rejected_with_mismatched_key_on_refunded_order` | Behaviour changed by FR-008: `…whatever_the_key[K2]` |
| `…::test_refund_endpoint_rejected_on_missing_order` | `…::test_another_tenants_order_looks_exactly_like_a_missing_one` |
| `…::test_refund_endpoint_rejected_when_header_missing` | `…::test_malformed_requests_are_refused` (no-headers case) |
| `test_refund_contract.py::test_refund_contract` | `test_refund_requests_contract.py` (contract deleted) |
