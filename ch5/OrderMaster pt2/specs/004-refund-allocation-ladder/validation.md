# Validation Log: 004-refund-allocation-ladder

Commands run from `src/OrderMaster`.

- **Test command (TC)**: `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider`
- **Fuzz command (FC)**: `PATH=.venv/bin:$PATH ./scripts/fuzz_contracts.sh`

## Pre-implementation

The eight remediation edits from `/speckit-analyze` (I1, I2, I3, U1, G1, U2, F1, F2) were applied to spec.md, plan.md and tasks.md before any code was written, at the user's choice on 2026-10-10.

## Baseline (T001–T002)

- Branch `004-refund-allocation-ladder` was created from `b42096d`.
- TC: 207 passed, 0 failed. TOTAL 1944 statements, 0 missed, 168 branches, 0 partial (100%). This matches research.md.

## Foundational (T003–T008)

- Red first: `test_ladder.py` failed at collection before `app/ladder.py` existed. The two new `test_refund_policy.py` tests failed before `get_assessor` was rung-aware.
- TC: 240 passed, 0 failed. Every production file under `app/` is at 100%. The only gap is `app/tests/refund_helpers.py`, lines 23–35 and 39–42: the new `seed_entry` and `review` helpers, which have no callers until the US1 tests. They are covered at the US1 checkpoint.
- `set_override` with a target equal to the active rung is a no-op (remediation I3), tested in `test_override_moves_only_down`.

## US1 (T009–T018)

- Red first: before T014, the new and changed US1 tests gave 45 failures and 7 errors (collection, missing review router).
- **Deviation (research R12)**: during T018, the review contract fuzz failed `positive_data_acceptance`. A body-less approve on a `kill_switch` entry got 422 although the request was schema-valid. State-dependent refusals now return 409. 422 stays for malformed input and for invalid order transitions (Principle IV). Both contracts, `test_review.py` (7 expectations) and quickstart rows 4c and 4h were updated, and the fuzz check was not weakened.
- Review lock proven necessary: with `_review_lock` replaced by `contextlib.nullcontext()` through a throwaway pytest plugin in the scratchpad, `test_approve_and_reject_cannot_both_win` fails (`assert 1 == 2`: both decisions returned 200). With the lock it passes.
- TC: 286 passed, 0 failed. Coverage 99%. The one gap is `app/resolution/service.py:251` (defaulting to the recommended ground), which US2 covers.
- Contract proof: `.venv/bin/python -m pytest -q -p no:cacheprovider app/tests/test_refund_requests_contract.py app/tests/test_review_contract.py --hypothesis-seed=20261010` gives 6 passed. The collectors saw 200 (rules), 202 (off), 409 (rejected replay), and 200 on list, approve and reject.
- FC: `refund-requests` 140 generated, 140 passed (seed 233655335754103632366167060494755308231). `review` 527 generated, 527 passed (seed 7419431790297804042599328722226340222). The "mostly rejected generated data" warnings are expected: random ids hit no seeded entry.

## US2 (T019–T021)

- Red first: `test_recommend.py` gave 11 failed and 7 passed before T020. The 7 that passed were the earlier-hold cases (their triggers already existed) and the no-message rows.
- TC: 304 passed, 0 failed. TOTAL 2691 statements, 0 missed, 216 branches, 0 partial (100%).
- SC-003 holds for DAMAGED, CHANGED_MIND, NOT_RECEIVED and WRONG_ITEM: the recommended (ground, amount) equals what `agent` mode pays for the same `call_model` reply.

## US3 (T022–T025)

- Red first: `test_ladder_router.py` and `test_ladder_contract.py` gave 23 failed and 1 passed before T024.
- **Deviation (research R13)**: the first ladder contract run failed on an undocumented 400. Bytes that are not valid UTF-8 are refused by Starlette before validation. 400 is now declared on all four body-taking operations. The contracts had to change; the code did not.
- TC: 328 passed, 0 failed. TOTAL 2810 statements, 0 missed, 216 branches, 0 partial (100%).
- Contract proof (three files, `--hypothesis-seed=20261010`): 8 passed.
- FC: ladder 133/133 (seed 261168556832138672350061670528300621157); refund-requests 140/140 (seed 137058665608734680226311932637525088370); review 530/530 (seed 334749288360409448034813272329680896015).

## Final (T026–T028)

Commit `b42096d` plus uncommitted feature changes on branch `004-refund-allocation-ladder`. `api/` holds `ladder`, `refund-requests` and `review` contracts.

**Defect found by the quickstart (row 4n), fixed in this change.** With no API key, the anthropic SDK raises `TypeError` while building request headers. That is not an `APIError`, so `call_model` let it escape, and every request on the `recommend` rung (and on `agent`, since 005) returned **500**. This contradicts `call_model`'s documented contract that no vendor exception escapes, and the spec's expectation that an unavailable model gets the request held.
- Fix: `call_model` now checks before the request that the client has an `api_key` or `auth_token`. If it has neither, it returns `""`, which the assessor treats as unusable. `TypeError` is not caught broadly, so programming errors still surface.
- Test first: `test_agent_assessor.py::test_a_missing_credential_returns_an_empty_reply` uses the real SDK with both credential variables removed. It failed with the `TypeError` before the fix and passes after; no network call is made.

**Section 1.** TC: 329 passed, 0 failed. TOTAL 2818 statements, 0 missed, 218 branches, 0 partial (100%). SC-006 holds: of the 207 tests at `b42096d`, only the R10 expectations changed (trigger `assessment_unusable` → `kill_switch` for `off` and `bogus`).

**Section 2.** Contract proof, `.venv/bin/python -m pytest -q -p no:cacheprovider app/tests/test_refund_requests_contract.py app/tests/test_review_contract.py app/tests/test_ladder_contract.py --hypothesis-seed=20261010`: 8 passed. FC: ladder 133/133 (seed 160161396681717291633663464977809864755); refund-requests 140/140 (seed 2815896442003058542352344048381531533); review 546/546 (seed 196331241153514882277922224132856478439).

**Section 3**, live server (`.venv/bin/uvicorn app.main:app --port 8000`). The server was started with `env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN`, so no model key was available. A real model call would send data to an external service, and that was not done unasked.

| Row | Expected | Observed | Result |
|---|---|---|---|
| 4a | report for `agent` | `{"active":"agent","configured":"agent","override":null}` | pass |
| 4b | 200, kill_switch active | 200, `active` and `override` = `kill_switch` | pass |
| 4c | 409, unchanged | 409 "agent is above the active rung kill_switch"; GET unchanged | pass |
| 4d | 202 `kill_switch` | 202 `kill_switch` | pass |
| 4e | one entry, flag true, message in payload, approvable | as expected, `rung` 1 | pass |
| 4f | `[]` | `[]` | pass |
| 4g | 404 | 404 "Review entry not found" | pass |
| 4h | 409, ground required | 409 "A ground is required to approve this entry." | pass |
| 4i | 200 refunded 50.0; order CANCELLED | 200, amount 50.0, ground DAMAGED; order CANCELLED 50.0 | pass |
| 4j | same body | byte-identical to 4i | pass |
| 4k | 200 refunded, stored refund | 200, same `refund_id`, reply stored | pass |
| 4l | 200 rejected | 200 `{"status":"rejected",...}` | pass |
| 4m | 409 rejected, no reason | 409 `{"status":"rejected","review_id":...}` | pass |
| 4n | no key: 202 `assessment_unusable` | first run: **500** (defect above). After the fix: 202 `assessment_unusable`, no traceback in the server log | pass after fix |
| 4o | with a recommendation: 200 at the recommended amount | **Not exercised live** (needs a model key). No-key variant: approving without a ground gives 409, with a ground 200. The recommendation path is covered by `test_recommend.py::test_approving_without_a_ground_pays_the_recommendation` | not run live |
| 4p | restart clears the override | before the restart, override `rules`; after it, `override: null` | pass |

**README (T026).** The README's new examples correspond to rows 4a, 4b and 4e–4l above, and each returned its documented status.

Cosmetic, not fixed: the template reply ends in "Approved by a reviewer.." with a double full stop, because the template appends "." to a reasoning that already ends in one. This existed before this feature (005's rules reasoning shows the same).

## Spec verification (T029)

A read-only `spec-verifier` agent ran the suite itself: 329 passed on five consecutive clean runs. Its verdict was that every safety property holds:
- no payout on rungs 1 or 3 without approval
- one decision per entry
- tenant isolation, with a foreign entry identical to a missing one
- reject-only triggers
- FR-013a precedence
- a downward-only override, where an equal target changes nothing
- SC-003 equality
- the kill-switch flag does not change the trigger

It found three PARTIAL items, all fixed:

| Item | Finding | Fix |
|---|---|---|
| FR-020 | On the verifier's first run, the 3 `test_refund_requests_contract.py` cases failed `FailedHealthCheck: filter_too_much` with a stale local `.hypothesis` database. Could not be reproduced afterwards (4 of 4 passed). Stale examples saved against an earlier contract are filtered on replay | All contract tests now use `settings(database=None)`. Checked: with `.hypothesis` moved aside, a run writes 0 example files. Seeded generation and every check still run |
| FR-007 | The list did not show the entry's tenant; `recommendation` entries had an empty payload, so the reviewer never saw the customer's request | List items include `tenant_id` (contract updated); `recommendation` holds store `message` and `caption`. Tests: the list test asserts `tenant_id`; the recommend test asserts the payload |
| SC-004 | No test showed that deciding does not re-run the agent | `test_recommend.py::test_a_reviewer_decides_with_one_list_call_and_one_decision_without_rerunning_the_agent`: model calls stay at 1 across one list call and one approve. It passed on first run; the behaviour was already correct |

After the fixes:
- TC: 330 passed, 0 failed, TOTAL 2840 statements, 0 missed, 218 branches, 0 partial (100%).
- Contract proof with `--hypothesis-seed=20261010`: 8 passed.
- FC: ladder 133/133 (seed 53971402564466579485240777606249872476); refund-requests 140/140 (seed 277888509237668453575562018518752727604); review 545/545 (seed 261810816996811147187440256222812914798).

Open items, not fixed in this feature:
- quickstart row 4o could not be run live without a model key (covered by automated tests)
- the "Approved by a reviewer.." double full stop from the reply template
- the per-process override (research R1)

## Convergence (T030)

`/speckit-converge` found one LOW `unrequested` item: the `call_model` credential check and its test were not in the plan artifacts. It is now research R14 and is listed in plan.md, Source Code (together with `test_ladder_router.py` and `test_review_concurrency.py`, which tasks T022 and T011 created but the plan's tree omitted). This was a documentation change only.
