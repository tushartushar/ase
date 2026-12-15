# Research: Refactor Rungs and Assessors

**Feature**: [spec.md](spec.md) | **Date**: 2026-10-11 | **Code baseline**: commit `f877310` (feature 004), branch `004-refund-allocation-ladder`

## Baseline

| Measurement | Command | Result |
|---|---|---|
| Suite and coverage | `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term -p no:cacheprovider` | 330 passed, 0 failed. TOTAL 2840 statements, 0 missed, 218 branches, 0 partial (100%) |
| Contract files (SC-002) | `shasum -a 256 api/*.yaml` | `ladder` fb8829e8…3bc3920, `refund-requests` 14b0cdae…2f42081, `review` ed6f4981…c9eb7d72cab |
| Places that patch `service.get_assessor` | `grep -rn get_assessor app/tests` | 6: `test_kill_switch.py` (2), `test_refund_requests.py`, `test_refund_requests_replay.py`, `test_refund_requests_concurrency.py`, `test_ladder_router.py`. `test_refund_policy.py` also calls `get_assessor()` directly in 7 assertions |
| Assertions on the stored rung | `grep -rn "\.rung\b" app/tests` | `entry.rung == 1` (`test_kill_switch.py`), `entry.rung == 3` (`test_recommend.py`), and `top["rung"] == 1` through the review API (`test_review.py`) |

Today one rung is spread across `app/ladder.py` (enum, names, configuration values), `app/refund_policy.py` (which assessor each rung uses) and `app/resolution/service.py` (an `if` for the kill switch and an `if` for recommend).

## R1. One module that defines the rungs

**Decision**: Add a new `app/rungs.py`. It holds a `RungPolicy` base class, the four policy classes (`KillSwitch`, `Rules`, `Recommend`, `Agent`), and `LADDER`, a tuple of policy instances ordered from bottom to top. Each policy declares, in one place:
- `name`: the rung's identity, e.g. `"recommend"`
- `config_values`: the `ORDERMASTER_ASSESSOR` values that select it
- `assessor()`: a `RefundAssessor`, or `None`
- `before_judging(ctx)` and `after_checks(ctx, decision)`: each returns a `Hold`, or `None`

**Rationale**: Spec FR-002 and FR-003 (Option A), SC-004 (each rung's definition under 25 lines). Position in the ladder is the policy's index in `LADDER`, so identity (the name) and position stay separate (FR-009).

**Alternatives considered**: A `Protocol` with no base class. Rejected: three rungs would repeat the same no-op hooks, while a base class with no-op defaults keeps each rung to what makes it different.

## R2. Policies return instructions; the pipeline acts

**Decision**: A hook returns `Hold(trigger, payload, extras)`, a frozen dataclass, or `None`. The pipeline's own `hold()` creates the review entry. Policies never call `escalate`, `update_status` or a composer.

**Rationale**: The pipeline stays the only place that holds or writes, so the 005 guarantee (every check that can hold a request runs before the single write) remains in one function (FR-005). Policies are pure, so they can be tested without stores.

**Alternatives considered**: Letting hooks call `escalate` directly. Rejected: side effects would spread into four classes.

## R3. Pipeline changes

**Decision**: In `process_refund_request`:
1. `policy = ladder.active_policy()`, read once at entry. This replaces `rung = active_rung()`.
2. After step 4: `if (h := policy.before_judging(ctx)) is not None: return hold(h)`. This replaces the kill-switch `if`.
3. Step 9: `assessment = (assessor or get_assessor(policy))(order, reason)`.
4. After step 12: `if (h := policy.after_checks(ctx, decision)) is not None: return hold(h)`. This replaces the recommend `if`.

`ctx` is a small frozen `RequestContext(order, message, caption)`. Every hold records `rung_name=policy.name`. The pipeline then contains no `Rung.` reference (SC-005).

**Rationale**: FR-005, FR-006, FR-008. The assessor and the hooks now come from the same policy object, which closes the 004 research R2 race by construction.

## R4. `get_assessor` stays as a thin, explicit wrapper

**Decision**: `refund_policy.get_assessor(policy=None)` becomes: resolve `policy or ladder.active_policy()`, then return `policy.assessor() or no_assessor()`. The service calls it with the policy it read. The six test patch points change from `lambda: x` to `lambda *_: x`, a set-up change that SC-001 allows. `test_refund_policy.py` calls `get_assessor()` with no argument and keeps its assertions unchanged.

**Rationale**: It keeps a single, named seam for tests to replace the assessor, and keeps `test_refund_policy.py` assertions untouched. The `policy` argument is what guarantees that the assessor and the hooks agree.

**Alternatives considered**:
- Removing `get_assessor`. Rejected: that changes assertions in `test_refund_policy.py`, which SC-001 forbids.
- Having tests patch policy objects. Rejected as more invasive than a one-token change per site.

## R5. Ladder logic works on names; `Rung` is derived

**Decision**: `app/ladder.py` reads `rungs.LADDER` at call time and works on names:
- `configured_name()`, `active_name()`, `active_policy()`, `position(name)`
- `set_override_name(name)`, `clear_override()`, `report()`

The override is stored as a name. For compatibility, `Rung` stays an `IntEnum`, generated once from `LADDER` (`KILL_SWITCH=1 … AGENT=4`), and `configured_rung()`, `active_rung()` and `set_override(target: Rung)` remain as thin conversions; `set_override(target)` calls `set_override_name(NAMES[target])`. No production code outside `app/ladder.py` calls the conversions (checked in validation.md, US1). `NAMES`, `BY_NAME`, `UpwardOverrideRefused` and `report()` keep their current behaviour, so `test_ladder.py` passes unchanged.

**Rationale**: FR-009. Ordering comes only from `LADDER`, and a policy's `config_values` replace the separate configuration table. An unknown configured value still falls to the bottom rung (FR-019 from 004).

**Residual limitation**: `Rung` is generated at import time. A rung added to `LADDER` at runtime (only the demonstration test in R8 does this) has no `Rung` member. Everything the pipeline, review and ladder endpoints use is name-based and does not depend on `Rung`.

## R6. Held entries store the name; the integer is derived

**Decision**: `HoldAndReviewEntry` replaces the stored `rung: Optional[int]` with `rung_name: Optional[str]`, plus a read-only `rung` property returning `ladder.position(rung_name)`. The property uses a lazy import to avoid the import cycle `models → ladder → rungs → guardrails → models`. `review_router` keeps returning `"rung": e.rung`.

**Rationale**: Clarification Q2 (the API keeps the integer; the stored identity is the name). `entry.rung == 1` and `top["rung"] == 1` stay true, so assertions don't change. `model_dump()` (used in the 004 FR-015 test) now contains `rung_name`; that test compares dumps taken before and after, so it is unaffected.

## R7. Assessors are unchanged

**Decision**: `app/refund_assessors.py` is not touched. Each policy references assessors through factory calls (`agent_assessor()`, `rule_based_assessor()`), fixed in code (Clarification Q3). `Recommend` and `Agent` share `agent_assessor` without duplicating it.

## R8. Proving the "easy to add" claims (SC-003)

**Decision**: Add a new test file, `app/tests/test_extensibility.py`:
- **Throwaway assessor**: subclass `Rules` with `assessor()` returning a stub that answers `DAMAGED`, and swap it into `LADDER`. A request is refunded at the DAMAGED price, and a NO_GROUND variant is held as `assessment_unusable`. Changes needed: the assessor, plus one policy reference.
- **Throwaway "shadow" rung**: insert a `Shadow` policy between `rules` and `recommend` by monkeypatching `rungs.LADDER`. It executes like rules and records an extra payload via `after_checks`, returning `None`. A request on it refunds. The test also asserts that `recommend` and `agent` now have positions 4 and 5, that an entry created earlier under `recommend` still has `rung_name == "recommend"`, and that the override still refuses upward moves.
- **Zero pipeline lines**: the test asserts `"Rung." not in inspect.getsource(process_refund_request)` (SC-005). That `process_refund_request` was not modified for the shadow rung is shown by the test simply passing.

## R9. Verifying "no behaviour change"

**Decision**: The completion gate is:
- the same 330 tests pass, with only the six set-up lines changed (`git diff` of `app/tests/` shows no changed `assert` lines in pre-existing tests);
- coverage stays at 100%;
- the three contract fuzz proofs pass;
- `shasum` of `api/*.yaml` matches the baseline;
- the live fuzz script passes.

## R10. Deviation found during implementation: override validation keeps 004's exact error body

**Supersedes** the error wording in task T011, which said an unknown rung name returns 422 with detail `"Unknown rung"`.

**What happened**: T011 replaced the override body's fixed `Literal["agent", "recommend", "rules", "kill_switch"]` with `rung: str` plus a manual check against `rungs.LADDER` (FR-008). The spec verifier (validation.md, T018) found that this changed the 422 *body* for a well-formed unknown name. `{"rung":"off"}` returned `{"detail":"Unknown rung"}`, where 004 returned FastAPI's `literal_error` array. Reproducing it showed a second change: `{"rung":5}` returned a `string_type` error. Neither was caught earlier: the existing test asserts only the status code, and `api/ladder.openapi.yaml` does not define the 422 body, so the contract fuzz cannot see it. Both changes break FR-001 (no observable behaviour change).

**Decision**: `OverrideBody.rung` uses a `mode="before"` validator. It checks the value against the names in `rungs.LADDER` and, for anything else, raises `PydanticCustomError("literal_error", "Input should be {expected}", {"expected": ...})`, listing the names top rung first. That reproduces the 004 body exactly, including for non-string input, while the set of valid names still comes from the ladder, so a new rung needs no edit to `app/ladder_router.py`.

**Evidence**: The 004 bodies were captured from a throwaway app built with the `Literal` from commit `f877310`. `app/tests/test_extensibility.py::test_an_unknown_rung_gets_exactly_the_004_validation_error` pins them for `"off"`, `"AGENT"` and `5`. It failed 3 of 3 before the fix and passes after. With a rung inserted, the message lists that rung too, which is what the fixed list would have said had it included it.

**Lesson**: a check on the status code alone does not prove a response unchanged. When refactoring an endpoint, pin its error bodies too.
