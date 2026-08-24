---

description: "Task list for: Refund Order Endpoint"
---

# Tasks: Refund Order Endpoint

**Input**: Design documents from `/specs/002-refund-order-endpoint/`
**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/refund-order.md](contracts/refund-order.md), [quickstart.md](quickstart.md)

**Tests**: Included — constitution Principle III mandates a happy-path and a
failure-mode test for new behavior, plus 100% branch coverage.

**Organization**: Tasks are grouped by user story (US1 = P1, US2 = P2 from
spec.md) so each can be implemented and tested independently.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to
- All file paths are exact and relative to the repository root

## Path Conventions

Single existing FastAPI project — no new directories. All work touches
`app/models.py`, `app/order_router.py`, and `app/tests/test_order_router.py`,
plus `README.md` in the Polish phase.

---

## Phase 1: Setup

**Purpose**: Confirm a clean baseline before making changes.

- [X] T001 Run `source .venv/bin/activate && python -m pytest app/tests/ --cov=app --cov-branch --cov-report=term-missing` from the repo root and confirm the existing suite (from `001-cancel-with-refund`) is green with 100% branch coverage, so any later failures are attributable to this feature's changes

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Data-model changes and the `update_status` extension every user
story's logic depends on.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T002 Add `refund_id: str` and `idempotency_key: Optional[str] = None` fields to the `Refund` model in `app/models.py` (per [data-model.md](data-model.md))
- [X] T003 Add `idempotency_key: Optional[str] = None` to `UpdateStatusRequest` in `app/models.py`
- [X] T004 Add a new `RefundResponse` model to `app/models.py` with fields `refund_id: str`, `amount: float`, `status: Literal["succeeded"]` — matching `api/refund.openapi.yaml`'s 200 schema exactly (no `refunded_at`, no `idempotency_key`)
- [X] T005 In `update_status` (`app/order_router.py`), when constructing a `Refund` (the `body.refunded and order.status in (CONFIRMED, SHIPPED)` branch), generate `refund_id=str(uuid4())` (reusing the existing `uuid4` import already used for order IDs) and pass through `idempotency_key=body.idempotency_key`

**Checkpoint**: Existing `001-cancel-with-refund` tests still pass unmodified (new fields have defaults, so existing assertions on `refund.amount`/`refund.refunded_at` are unaffected) — foundation ready for user story work.

---

## Phase 3: User Story 1 - Issue a refund for an order via a dedicated endpoint (Priority: P1) 🎯 MVP

**Goal**: `POST /orders/{id}/refund` with a valid `Idempotency-Key` header
refunds a CONFIRMED/SHIPPED order and returns `refund_id`/`amount`/`status`;
repeating the same request with the same key returns the original result
without creating a second refund.

**Independent Test**: Create an order, advance it to CONFIRMED, call the
refund endpoint with a fresh `Idempotency-Key`, and verify a 200 response
with `refund_id`, correct `amount`, and `status: "succeeded"`. Then repeat
the identical call and verify the same `refund_id` comes back.

### Tests for User Story 1 ⚠️

> Write these first; they must fail with a 404 (route doesn't exist yet)
> until T009 lands.

- [X] T006 [US1] Add `test_refund_endpoint_issues_refund_on_confirmed_order` to `app/tests/test_order_router.py`: create an order, advance to CONFIRMED, `POST /orders/{id}/refund` with header `Idempotency-Key: <a uuid4 string>`, assert 200 and body `{"refund_id": <str>, "amount": 2 * 9.99, "status": "succeeded"}`
- [X] T007 [US1] Add `test_refund_endpoint_issues_refund_on_shipped_order` to `app/tests/test_order_router.py`: same as T006 but advance to CONFIRMED then SHIPPED first
- [X] T008 [US1] Add `test_refund_endpoint_replay_same_key_returns_original_result` to `app/tests/test_order_router.py`: perform a successful refund as in T006, then repeat the exact same request (same order, same `Idempotency-Key`), assert 200 and that the response body — especially `refund_id` — is identical to the first call's

### Implementation for User Story 1

- [X] T009 [US1] Add a `POST /{order_id}/refund` route (`refund_order`) to `app/order_router.py`: accept `Idempotency-Key` as a required header (typed so FastAPI validates it as a UUID, matching `api/refund.openapi.yaml`'s `format: uuid`); look up the order; if it exists, has a `refund`, and that refund's `idempotency_key` matches the incoming header, return a `RefundResponse` built from the stored refund directly; otherwise delegate to `update_status(order_id, UpdateStatusRequest(status=CANCELLED, refunded=True, idempotency_key=<incoming key as str>))` and build the `RefundResponse` from its result (per [contracts/refund-order.md](contracts/refund-order.md) and [data-model.md](data-model.md)'s Endpoint Decision Table)

**Checkpoint**: `pytest app/tests/ -k refund_endpoint` passes; User Story 1 is independently functional — the core refund endpoint works end-to-end, including idempotent replay.

---

## Phase 4: User Story 2 - Reject refunds on orders that aren't refundable (Priority: P2)

**Goal**: The refund endpoint rejects requests against orders that aren't in
a refundable state (PENDING, DELIVERED, already-CANCELLED-with-a-different-key)
and against missing order IDs or a missing/malformed `Idempotency-Key`
header, without creating or corrupting any refund data.

**Independent Test**: Attempt a refund on a PENDING order and confirm 422
with nothing recorded; attempt on a missing order ID and confirm 404;
attempt with the header omitted and confirm 422.

### Tests for User Story 2 ⚠️

- [X] T010 [US2] Add `test_refund_endpoint_rejected_on_pending_order` to `app/tests/test_order_router.py`: create an order (stays PENDING), `POST /orders/{id}/refund` with a valid `Idempotency-Key`, assert 422 and that a follow-up `GET` shows the order still PENDING with no refund
- [X] T011 [US2] Add `test_refund_endpoint_rejected_on_delivered_order` to `app/tests/test_order_router.py`: advance an order to DELIVERED, call the refund endpoint, assert 422
- [X] T012 [US2] Add `test_refund_endpoint_rejected_with_mismatched_key_on_refunded_order` to `app/tests/test_order_router.py`: successfully refund an order (as in T006), then call the refund endpoint again on the same order with a *different* `Idempotency-Key`, assert 422 and that the stored refund (via `GET`) is unchanged from the first call
- [X] T013 [US2] Add `test_refund_endpoint_rejected_on_missing_order` to `app/tests/test_order_router.py`: `POST /orders/no-such-id/refund` with a valid `Idempotency-Key`, assert 404
- [X] T014 [US2] Add `test_refund_endpoint_rejected_when_header_missing` to `app/tests/test_order_router.py`: `POST /orders/{id}/refund` with no `Idempotency-Key` header at all, assert 422

### Implementation for User Story 2

- [X] T015 [US2] Verify (no code change expected): the `refund_order` route from T009 correctly falls through to `update_status` for all four rejection cases above, relying on `update_status`'s pre-existing PENDING/terminal-state/not-found guards from `001-cancel-with-refund`, and on FastAPI's built-in required-header validation for the missing-header case. If T010–T014 reveal a gap, fix `refund_order` (not `update_status`) to close it.

**Checkpoint**: `pytest app/tests/` passes in full; both user stories independently functional.

---

## Phase 5: Polish & Cross-Cutting Concerns

**Purpose**: Documentation and end-to-end validation.

- [X] T016 Update `README.md` to document `POST /orders/{id}/refund`: required `Idempotency-Key` header, example request/response, and a note that it's an alternate entry point to the same cancel-with-refund behavior as `PATCH /orders/{id}/status` with `refunded: true`
- [X] T017 Run `pytest app/tests/ --cov=app --cov-branch --cov-report=term-missing` and confirm 100% branch coverage on `app/order_router.py` and `app/models.py` (constitution Principle III); add tests for any uncovered branch
- [X] T018 Manually run the five scenarios in [quickstart.md](quickstart.md) against a running `uvicorn app.main:app` instance and confirm each matches its expected status code and body

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — run first
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories
- **User Story 1 (Phase 3)**: Depends on Foundational only
- **User Story 2 (Phase 4)**: Depends on Foundational and on the route T009 created — its tests exercise guards that already exist in `update_status`, so implement after US1
- **Polish (Phase 5)**: Depends on both user stories being complete
- **Contract-Conformance Testing (Phase 6)**: Depends on Phases 1–5 being
  complete; see its own "Dependencies for Phase 6" subsection below

### Within Each User Story

- Tests are written first and must fail (404, since the route doesn't exist) before the corresponding implementation task
- T006–T008 (US1 tests) will 404 until T009 lands
- T010–T014 (US2 tests) exercise pre-existing `update_status` guards plumbed through the new route — they should pass as soon as T009 lands, and T015 is a verification step, not new logic, unless a gap is found

### Parallel Opportunities

- T002, T003, and T004 all edit `app/models.py` sequentially — no `[P]` within Phase 2
- Within each story's test block, individual test-writing tasks are logically independent but land in the same file (`app/tests/test_order_router.py`) in sequence — no `[P]` marked, consistent with `001-cancel-with-refund`'s tasks.md
- T016 (README) has no code dependency on T017/T018 and could run in parallel with them in principle, but is left unmarked since it's a single quick task with no meaningful parallelism benefit here

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup (confirm green baseline)
2. Complete Phase 2: Foundational (model + `update_status` extension)
3. Complete Phase 3: User Story 1 (refund endpoint + idempotent replay)
4. **STOP and VALIDATE**: `pytest app/tests/ -k refund_endpoint` passes; manually verify Scenarios 1–2 from quickstart.md
5. This alone delivers the feature's core value — a dedicated, idempotent refund endpoint matching the published OpenAPI contract

### Incremental Delivery

1. Setup + Foundational → baseline confirmed, models and `update_status` ready
2. Add User Story 1 → refund endpoint works, including replay → MVP demoable
3. Add User Story 2 → confirms rejection guards are correctly wired through the new route → contract fully satisfied
4. Polish → README updated, full coverage confirmed, quickstart validated end-to-end

---

## Notes

- No `[P]` markers appear within Phases 2–4 because nearly every task edits
  one of two shared files (`app/models.py`, `app/order_router.py`) or the
  shared test file in a required sequence.
- T015 is deliberately a verification task, not an implementation task —
  the rejection behavior it checks already exists in `update_status` from
  `001-cancel-with-refund`; this feature's job is to plumb the new route
  through it correctly, not reimplement it.
- Commit after each task or logical group; stop at each phase checkpoint to
  validate that story independently before continuing.

---

## Phase 6: Contract-Conformance Testing (Constitution Principle VII, added 2026-07-25)

**Purpose**: Close the compliance gap flagged when Principle VII was
ratified: this endpoint's only contract-conformance proof was hand-written
`TestClient` tests (T006–T014) authored by the same agent that implemented
it, which Principle VII now forbids as contract proof. This phase is
cross-cutting (not per-user-story) — it doesn't change the endpoint's
behavior, only how its contract conformance is proven. See
`plan.md`'s amended Constitution Check and `research.md`'s "Schemathesis
proves contract conformance" decision for full rationale.

**Independent Test**: `pytest app/tests/test_refund_contract.py` passes with
zero failures (no 5xx responses, no schema/status-code violations).

- [X] T019 Fix a schema defect in `api/refund.openapi.yaml`: the path
  `/orders/{id}/refund` references an `id` path parameter that is never
  declared under `parameters` (only `Idempotency-Key`, a header, is
  declared) — per OpenAPI 3.1 this is invalid, and Schemathesis will very
  likely fail to load or generate valid requests against the schema without
  it. Add `{name: id, in: path, required: true, schema: {type: string}}`
  alongside the existing `Idempotency-Key` parameter. This is a correction
  to an authoring defect in the contract file, not a behavior change — flag
  it explicitly before committing, per constitution Principle VI treating
  this file as authoritative
- [X] T020 Add `schemathesis` as a test-only dependency (`pip install
  schemathesis` in `.venv`), installed the same ad hoc way `pytest`/
  `pytest-cov` already are in this project — not tracked in
  `requirements.txt`, which currently holds only runtime dependencies
- [X] T021 Create `app/tests/test_refund_contract.py`: load
  `api/refund.openapi.yaml` via Schemathesis (e.g.
  `schemathesis.openapi.from_path(...)`), and run its generated test cases
  directly against the ASGI app (`app.main.app`) without needing a live
  `uvicorn` server (Schemathesis supports calling an ASGI app in-process —
  use whichever mechanism the installed Schemathesis version provides, e.g.
  `case.call_asgi(app)` plus `case.validate_response(response)`, or the
  `schema.parametrize()` pytest-integration pattern). Assert no 5xx
  responses and that every response conforms to the schema declared in
  `api/refund.openapi.yaml`
- [X] T022 Run `pytest app/tests/test_refund_contract.py -v` and confirm the
  suite passes with zero failures; if T019's fix was insufficient for the
  installed Schemathesis version to generate valid cases, resolve the
  remaining schema issue in `api/refund.openapi.yaml` (not by weakening the
  test)
- [X] T023 Update `plan.md`'s Constitution Check table: change the
  Principle VII row's Result from "PASS once `/speckit-tasks`/
  `/speckit-implement` add the Schemathesis suite" to plain "PASS", now
  that `test_refund_contract.py` exists and passes

**Checkpoint**: `pytest app/tests/test_refund_contract.py` passes;
`pytest app/tests/test_order_router.py` continues to pass unchanged (no
tests removed — the hand-written tests are kept as internal-logic coverage,
per Principle VII's carve-out, matching `plan.md`'s original design);
branch coverage on `app/order_router.py` remains 100%. Principle VII is
satisfied for this endpoint with no remaining gap.

### Dependencies for Phase 6

- Depends on Phases 1–5 being complete (the endpoint must exist to fuzz it) — already true
- T019 blocks T021/T022 (Schemathesis needs a valid schema to load)
- T020 blocks T021 (the library must be installed before the test file can import it)
- T023 (docs-only) depends on T022 passing first

### Parallel Opportunities

- T019 (contract file fix) and T020 (dependency install) touch different
  files and can run in parallel with each other

---

## Phase 7: Convergence

- [X] T026 Add a short comment at the top of the refund-endpoint test
  section in `app/tests/test_order_router.py` stating it covers internal
  business logic only (idempotent replay, refund amount correctness), not
  contract conformance — making true the cross-reference that
  `app/tests/test_refund_contract.py`'s docstring already claims exists,
  per `plan.md` (research.md)
