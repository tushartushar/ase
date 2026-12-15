# Validation Log: 006-refactor-rungs-assessors

Commands run from `src/OrderMaster`.

- **Test command (TC)**: `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider`
- **Behaviour gate (BG)**: TC passes, and `git diff --diff-filter=M f877310 -- app/tests | grep -E '^[-+]\s*assert'` prints nothing.

## Baseline (T001–T002)

- Branch `006-refactor-rungs-assessors` was created from `f877310`.
- TC: 330 passed, 0 failed. TOTAL 2840 statements, 0 missed, 218 branches, 0 partial (100%).
- `shasum -a 256 api/*.yaml`:
  - `ladder` fb8829e83cd5293632a6bafd14d56d3eda38171ee458d5bd563f0d1a13bc3920
  - `refund-requests` 14b0cdae7c4920fcaf9ec6f6a892b32de0c95a8543c1c46f2493eb59f2f42081
  - `review` ed6f49811f517b17ff7aff203057606c59f40a5eba8495931b065c9eb7d72cab

All three match research.md.

## Foundational (T003–T005)

- Red first: `test_rungs.py` errored at collection before `app/rungs.py` existed.
- `.venv/bin/python -c "import app.rungs"` imports cleanly, with no cycle.
- TC: 349 passed (330 + 19 new), 0 failed, TOTAL 2944 statements, 0 missed (100%). Nothing outside the tests imports `app.rungs` yet, so behaviour cannot have changed.
- An extra test, `test_a_rung_must_declare_its_assessor`, covers the base class's `NotImplementedError` instead of excluding that line.
- SC-004 line counts (class body, excluding docstrings, comments and blank lines): KillSwitch 8, Rules 5, Recommend 13, Agent 5. All are within the 25-line limit.

## US1 (T006–T012)

- After each of T006 (ladder rewrite), T007 (`get_assessor(policy)`) and T008–T010 (held entries, pipeline, set-up lines), the behaviour gate held: TC passed and `git diff --diff-filter=M f877310 -- app/tests | grep -E '^[-+]\s*assert'` printed nothing.
- T010 changed exactly 6 set-up lines in 5 files (`git diff --diff-filter=M --stat f877310 -- app/tests`: 5 files changed, 6 insertions, 6 deletions), all from `lambda: x` to `lambda *_: x` (or `def f(*_)`).
- T011: the override endpoint validates rung names against `rungs.LADDER`. Unknown names still get 422, the 004 tests pass unchanged, and the contract is untouched.
- **Gate at T012**:
  - TC: 349 passed, 0 failed, 100% branch coverage.
  - Contract hashes are identical to the baseline (ladder fb8829e8…, refund-requests 14b0cdae…, review ed6f4981…).
  - Contract proof with `--hypothesis-seed=20261010`: 8 passed.
  - FC: ladder 133/133 (seed 187482007679150036214935538528624971159); refund-requests 140/140 (seed 253244873512800625813509192518721467666); review 459/459 (seed 337529928152654559234086434381285901936).
  - The review run printed "Too many generated examples are filtered out for this operation" for the first time. It is a generation warning: all 459 cases passed. Recorded as observed, not investigated.
  - SC-005: `grep -n "Rung\." app/resolution/service.py` prints nothing.
  - U2: no production code outside `app/ladder.py` calls `configured_rung()` or `active_rung()`.

## US2–US3 (T013–T015)

- `app/tests/test_extensibility.py`: 8 tests, all passing on the first run with **no production change**, as the design predicted.
  - A throwaway assessor is plugged in by substituting one policy.
  - A throwaway `shadow` rung is inserted between `rules` and `recommend`. It refunds; an existing `recommend` entry keeps its name while its position goes from 3 to 4; `agent` moves to 5; the override reaches `shadow` over HTTP (200) and refuses `recommend` (409).
  - The pipeline holds no rung name as a string literal and no `Rung.` reference.
- **Mutation check for FR-006**: a throwaway pytest plugin (scratchpad `reread_mutant.py`) swapped `get_assessor`'s code for a version that ignores its `policy` and re-reads the active rung. `test_the_assessor_and_the_hooks_come_from_one_rung_read` then failed (`assert 1 == 0`: the rules assessor ran and the model was never called). With the real code it passes. The test detects the defect it was written for.
- The only helper change: `seed_entry` gained an optional `rung_name` argument. No assertion lines were changed.
- TC: 357 passed, 0 failed, TOTAL 3048 statements, 0 missed, 224 branches, 0 partial (100%). The behaviour gate prints nothing.

## Final (T016–T017)

Commit `f877310` plus uncommitted changes on branch `006-refactor-rungs-assessors`.

**README (T016).** "Allocation ladder" now points to `app/rungs.py` and to `contracts/rung-policy.md`. While editing, a rendering defect from 004 was fixed: a line beginning with `> \`rules\`` was being shown as a quote block. `grep -n "^>" README.md` now prints nothing.

**Quickstart section 1 (behaviour unchanged).**
- TC: 357 passed, 0 failed, TOTAL 3048 statements, 0 missed, 224 branches, 0 partial (100%).
- `shasum -a 256 api/*.yaml` matches the baseline exactly for all three files (SC-002).
- Contract proof with `--hypothesis-seed=20261010`: 8 passed.
- FC: ladder 133/133 (seed 82234070290351878523942861274822714650); refund-requests 140/140 (seed 254119906924985079458955347566828566721); review 552/552 (seed 278148890213765359153221438431982767837). The US1 "filtered out" warning did not recur.
- `git diff --diff-filter=M f877310 -- app/tests | grep -E '^[-+]\s*assert'` printed nothing (SC-001).

**Section 2.**
- SC-005: `grep -n "Rung\." app/resolution/service.py` prints nothing, and the AST test confirms no rung name appears as a string literal.
- SC-004, policy class lengths: KillSwitch 8, Rules 5, Recommend 13, Agent 5 lines.

**Section 3.** `test_extensibility.py` has 8 passed (see US2–US3).

**Section 4 (live spot-check).** The server was run with `ORDERMASTER_ASSESSOR=agent` and without a model key. 004 rows 4a–4m gave results identical to `specs/004-refund-allocation-ladder/validation.md` (status codes, triggers, `suspected_injection`, `approvable`, messages), with 0 tracebacks in the server log.

## Spec verification (T018)

A read-only `spec-verifier` agent ran the suite (357 passed, 100%) and the live fuzz (exit 0), and checked that `git diff f877310 -- api` is empty and that no assertion lines changed. It marked every requirement SATISFIED except one:

| Item | Finding | Fix |
|---|---|---|
| FR-001 — PARTIAL | T011 replaced the override body's `Literal[...]` with `str` plus a manual check, which changed the 422 body for a well-formed unknown name. `{"rung":"off"}` gave `{"detail":"Unknown rung"}` where 004 returned FastAPI's `literal_error` array. Reproduced here, along with a second difference the verifier did not list: `{"rung":5}` gave a `string_type` error instead of `literal_error`. Not caught because the old test asserted only the status code and the contract does not define the 422 body | `OverrideBody.rung` now uses a `mode="before"` validator that checks against `rungs.LADDER` and raises `PydanticCustomError("literal_error", ...)` with names listed top first, reproducing the 004 body exactly. The baseline bodies were captured from a throwaway app using commit `f877310`'s `Literal` (scratchpad `baseline_422.py`) and pinned in `test_extensibility.py::test_an_unknown_rung_gets_exactly_the_004_validation_error` for `"off"`, `"AGENT"` and `5`. That test failed 3 of 3 before the fix and passes after |
| SC-004 — satisfied, but untested | Checked only by inspection | Added `test_each_rung_is_defined_in_at_most_25_lines` as a permanent guard |

After the fixes:
- TC: 361 passed, 0 failed, TOTAL 3069 statements, 0 missed, 228 branches, 0 partial (100%).
- No assertion lines changed; `git diff f877310 -- api` is empty.
- Contract proof: 8 passed.
- FC: ladder 133/133 (seed 260242263483473201539467298579902557760); refund-requests 140/140 (seed 133910654677539935594081461367810325540); review 547/547 (seed 245242332402119489982926219378651751136).

Lesson recorded for future refactors: a status-code check does not prove a response is unchanged. Characterization tests should pin error bodies, not just status codes.

## Convergence (T019–T020)

`/speckit-converge` found two LOW findings, both in the documents (no code change):
- T019: research.md now has `R10`, recording the override-validation decision that supersedes T011's `"Unknown rung"` wording, with its evidence and the lesson learned.
- T020: research R5's function list now matches `app/ladder.py`: `set_override_name(name)`, with `set_override(target: Rung)` as the compatibility wrapper.

TC after the edits: unchanged (documentation only).
