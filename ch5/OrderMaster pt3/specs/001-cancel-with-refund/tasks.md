---

description: "Task list for: Cancel Order With Refund"
---

# Tasks: Cancel Order With Refund

**Input**: Design documents from `/specs/001-cancel-with-refund/`
**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/update-status.md](contracts/update-status.md), [quickstart.md](quickstart.md)

**Tests**: Included — constitution Principle III mandates a happy-path and a
failure-mode test for new behavior, plus 100% branch coverage.

**Organization**: Tasks are grouped by user story (US1 = P1, US2 = P2, US3 = P3
from spec.md) so each can be implemented and tested independently.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to
- All file paths are exact and relative to the repository root

## Path Conventions

Single existing FastAPI project — no new directories. All work touches
`app/models.py`, `app/order_router.py`, `app/tests/test_order_router.py`, and
(Polish phase only) `app/bulk_cancel.py` / `README.md`.

---

## Phase 1: Setup

**Purpose**: Confirm a clean baseline before making changes. No new
dependencies or scaffolding are needed (per plan.md Technical Context).

- [X] T001 Run `pytest app/tests/ --cov=app --cov-branch` from the repo root and confirm the existing suite is green with its current coverage, so any later failures are attributable to this feature's changes

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Data-model changes every user story's logic depends on.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T002 Add a `Refund` model to `app/models.py` with `amount: float` and `refunded_at: datetime` (per [data-model.md](data-model.md))
- [X] T003 Add an optional `refund` field of type `Refund` (default absent) to the `Order` model in `app/models.py` (depends on T002)
- [X] T004 Add a `refunded` boolean field, defaulting to false, to `UpdateStatusRequest` in `app/models.py`

**Checkpoint**: Models compile and existing tests still pass unmodified — foundation ready for user story work.

---

## Phase 3: User Story 1 - Cancel a paid order and record its refund (Priority: P1) 🎯 MVP

**Goal**: A CONFIRMED or SHIPPED order can be cancelled with the refunded flag set to true, producing a CANCELLED order carrying a refund record for the full order total.

**Independent Test**: Create an order, advance it to CONFIRMED, request the CANCELLED transition with the refunded flag set to true, and verify the response is CANCELLED with the refund amount equal to the order total and a refund timestamp set.

### Tests for User Story 1 ⚠️

> Write these first; T005/T006 modify existing tests that currently assert the *old* plain-cancel-from-paid-status behavior (see plan.md's breaking-change note) — they must fail against the current implementation until T007 lands.

- [X] T005 [US1] Modify `test_transition_confirmed_to_cancelled` in `app/tests/test_order_router.py` (currently ~line 159) to request the CANCELLED transition with the refunded flag set to true, and assert the response includes a refund amount equal to the order total and a non-null refund timestamp
- [X] T006 [US1] Modify `test_transition_shipped_to_cancelled` in `app/tests/test_order_router.py` (currently ~line 171) the same way, for the SHIPPED to CANCELLED path

### Implementation for User Story 1

- [X] T007 [US1] In `update_status` (`app/order_router.py`), when the requested target is CANCELLED, the refunded flag is true, and the order's current lifecycle state is CONFIRMED or SHIPPED: compute the order total, construct a refund record (amount plus current timestamp), and attach it to the updated order alongside the CANCELLED transition (FR-001, FR-002)

**Checkpoint**: `pytest app/tests/ -k cancelled` passes; User Story 1 is independently functional — cancel-with-refund works end-to-end for paid orders.

---

## Phase 4: User Story 2 - Reject refund requests on unpaid orders, and require refund on paid ones (Priority: P2)

**Goal**: A refund request on a PENDING order is rejected (nothing was captured yet); a plain cancel (refunded not requested) on a CONFIRMED/SHIPPED order is rejected (payment must be accounted for). Plain cancel on PENDING keeps working unchanged.

**Independent Test**: (a) Create an order (PENDING), request the CANCELLED transition with the refunded flag set to true, expect 422 and the order still PENDING. (b) Advance an order to CONFIRMED, request the CANCELLED transition with no refunded flag set, expect 422.

### Tests for User Story 2 ⚠️

- [X] T008 [US2] Add `test_refund_rejected_on_pending_order` to `app/tests/test_order_router.py`: PENDING order, refunded flag true, assert 422 and the order remains PENDING with no refund
- [X] T009 [US2] Add `test_plain_cancel_rejected_on_confirmed_order` to `app/tests/test_order_router.py`: CONFIRMED order, CANCELLED transition requested with the refunded flag omitted, assert 422
- [X] T010 [US2] Add `test_plain_cancel_rejected_on_shipped_order` to `app/tests/test_order_router.py`: SHIPPED order, CANCELLED transition requested with the refunded flag omitted, assert 422
- [X] T011 [US2] Confirm `test_transition_pending_to_cancelled` in `app/tests/test_order_router.py` (~line 147) still passes unmodified — plain cancel from PENDING remains allowed (FR-006); update only if the assertion needs to explicitly check the refund field is absent

### Implementation for User Story 2

- [X] T012 [US2] In `update_status` (`app/order_router.py`), after the existing not-found/terminal-state checks, add: if the requested target is CANCELLED, the refunded flag is true, and the order's current lifecycle state is PENDING, raise 422 (FR-003)
- [X] T013 [US2] In the same function, add: if the requested target is CANCELLED, the refunded flag is falsy, and the order's current lifecycle state is CONFIRMED or SHIPPED, raise 422 (FR-007)

**Checkpoint**: `pytest app/tests/ -k "refund or cancelled"` passes; User Stories 1–2 both independently functional.

---

## Phase 5: User Story 3 - Prevent duplicate or out-of-sequence refunds (Priority: P3)

**Goal**: Refund requests on orders already in a terminal state (DELIVERED, CANCELLED) or on a nonexistent order ID are rejected, so a refund can never be recorded twice or fabricated for a missing order.

**Independent Test**: Cancel-with-refund an order once (now CANCELLED), then repeat the identical request — expect 422 the second time. Separately, request cancel-with-refund on an unknown order ID — expect 404.

### Tests for User Story 3 ⚠️

- [X] T014 [US3] Add `test_refund_rejected_on_delivered_order` to `app/tests/test_order_router.py`: advance an order to DELIVERED, request CANCELLED with the refunded flag true, assert 422
- [X] T015 [US3] Add `test_refund_rejected_on_already_cancelled_order` to `app/tests/test_order_router.py`: cancel-with-refund an order, then repeat the identical request, assert the second call is 422 and the original refund record is unchanged
- [X] T016 [US3] Add `test_refund_rejected_on_missing_order` to `app/tests/test_order_router.py`: request the CANCELLED transition with the refunded flag true against an order id that does not exist, assert 404

### Implementation for User Story 3

- [X] T017 [US3] In `update_status` (`app/order_router.py`), confirm the existing not-found (404) and valid-transitions terminal-state (422) checks execute *before* the new refund-eligibility checks from T012/T013, so DELIVERED/CANCELLED and missing-order requests are rejected by the pre-existing guards without ever reaching the new refund logic — reorder if T007/T012/T013 were inserted earlier in the function body

**Checkpoint**: `pytest app/tests/` passes in full; all three user stories independently functional.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Address the bulk-cancel side effect flagged in plan.md, and validate the feature end-to-end.

- [X] T018 [P] Update `bulk_cancel` in `app/bulk_cancel.py`: catch the 422 raised by `update_status` when a CONFIRMED/SHIPPED order is cancelled without a refund, and add that order ID to the skipped list instead of letting the exception propagate (per user decision: bulk-cancel skips paid orders silently, matching its existing not-found/terminal-state skip behavior)
- [X] T019 [P] Add `test_bulk_cancel_skips_confirmed_order` to `app/tests/test_order_router.py`: bulk-cancel a list containing a CONFIRMED order, assert it lands in the skipped list (not the cancelled list) and no exception is raised
- [X] T020 Update `README.md`'s "Advance status" API section to document the refunded field and the breaking-change behavior (CONFIRMED/SHIPPED orders now require the refunded flag to cancel)
- [X] T021 Run `pytest app/tests/ --cov=app --cov-branch` and confirm 100% branch coverage on `app/order_router.py` and `app/bulk_cancel.py` (constitution Principle III); add tests for any uncovered branch
- [X] T022 Manually run the four scenarios in [quickstart.md](quickstart.md) against a running `uvicorn app.main:app` instance and confirm each matches its expected status code and body

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — run first
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories
- **User Story 1 (Phase 3)**: Depends on Foundational only
- **User Story 2 (Phase 4)**: Depends on Foundational; builds on the same `update_status` branch T007 introduced, so implement after US1 even though it's a separate concern
- **User Story 3 (Phase 5)**: Depends on Foundational; verifies/orders guards relative to T007/T012/T013, so implement after US1 and US2
- **Polish (Phase 6)**: Depends on all three user stories being complete

### Within Each User Story

- Tests are written first and must fail before the corresponding implementation task
- T005/T006 (US1 tests) will fail immediately after Phase 2 (models exist but `update_status` doesn't yet honor the refunded flag) until T007 lands
- T008–T011 (US2 tests) will fail until T012/T013 land
- T014–T016 (US3 tests) exercise pre-existing guards but should be added and passing only after T017 confirms ordering

### Parallel Opportunities

- T018 and T019 (Phase 6) touch different files (`bulk_cancel.py` vs `test_order_router.py`) and can run in parallel with each other, but both depend on Phase 5 being complete
- All other tasks touch shared files (`app/models.py`, `app/order_router.py`, `app/tests/test_order_router.py`) in a sequence where each task depends on the previous one in its phase, so no further [P] parallelization applies within Phases 1–5

---

## Parallel Example: Phase 6

```bash
# These two can run in parallel — different files:
Task: "Update bulk_cancel in app/bulk_cancel.py to skip 422s from update_status"
Task: "Add test_bulk_cancel_skips_confirmed_order to app/tests/test_order_router.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup (confirm green baseline)
2. Complete Phase 2: Foundational (model changes)
3. Complete Phase 3: User Story 1 (cancel-with-refund success path)
4. **STOP and VALIDATE**: `pytest app/tests/ -k cancelled` passes; manually verify Scenario 1 from quickstart.md
5. This alone delivers the feature's core value — a paid order can be cancelled with a refund recorded

### Incremental Delivery

1. Setup + Foundational → baseline confirmed, models ready
2. Add User Story 1 → cancel-with-refund works → MVP demoable
3. Add User Story 2 → unpaid orders can't get fake refunds; paid orders can't skip refund → closes the financial-integrity gap identified in `/speckit-clarify`
4. Add User Story 3 → duplicate/terminal-state/missing-order guards confirmed → data integrity locked down
5. Polish → bulk-cancel side effect fixed, README updated, full coverage confirmed

---

## Notes

- No [P] markers appear in Phases 1–5 because nearly every task edits one of
  three shared files (`app/models.py`, `app/order_router.py`,
  `app/tests/test_order_router.py`) in a required sequence — marking them
  parallel would risk merge conflicts, not save time.
- T005/T006 modify two *existing* tests rather than adding new ones, because
  those tests currently encode the pre-clarification behavior (plain cancel
  succeeding from CONFIRMED/SHIPPED) that this feature deliberately changes.
- Commit after each task or logical group; stop at each phase checkpoint to
  validate that story independently before continuing.
