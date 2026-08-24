# Implementation Plan: Cancel Order With Refund

**Branch**: `001-cancel-with-refund` | **Date**: 2026-07-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-cancel-with-refund/spec.md`

## Summary

Add a refund-tracking option to order cancellation. A CONFIRMED or SHIPPED
order (payment presumed captured) can only be cancelled by requesting a
refund, which records the full order total and a timestamp on the order; a
PENDING order (nothing captured yet) can still be plain-cancelled with no
refund, and refund requests on PENDING orders are rejected. This is
implemented as an extension to the existing `update_status` transition
endpoint — the single point through which all order transitions happen — not
a new endpoint or a new persistence layer.

## Technical Context

**Language/Version**: Python 3.11+ (matches existing codebase; no new syntax required)

**Primary Dependencies**: FastAPI (>=0.111.0), Pydantic (via FastAPI), uvicorn — all already in `requirements.txt`; no new dependencies needed

**Storage**: In-memory `dict[str, Order]` in `app/store.py` (existing) — the refund becomes a field embedded in the existing `Order` model, not a new store or table

**Testing**: pytest + FastAPI `TestClient`, following the existing pattern in `app/tests/test_order_router.py`

**Target Platform**: Linux/macOS server process (uvicorn), single-process — matches current deployment model

**Project Type**: Single web-service project (existing `app/` package)

**Performance Goals**: N/A — no performance targets stated or implied; single in-process dict lookup, same cost profile as existing transitions

**Constraints**: Must not add a database, auth, background jobs, external integrations, or persistence abstraction (constitution Principles II & V); must not change the 422 status code contract for invalid transitions (Principle IV); all transitions must continue to route through `update_status` in `app/order_router.py` (Principle I)

**Scale/Scope**: Same as existing app — single feature addition to one endpoint's request/response shape, no new endpoints

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Result |
|---|---|---|
| I. State machine is single source of truth | Refund logic is added inside `update_status` in `app/order_router.py`; no new mutation path for `order.status` is introduced. | PASS |
| II. Deliberate simplicity over hardening | No database, auth, queue, or external integration is added. Refund is a plain record (amount + timestamp), matching the spec's explicit "record-only" decision, made after surfacing the payment-integration question to the user during `/speckit-specify`. | PASS |
| III. Test-first, full-branch coverage | Plan requires new `TestClient` tests for every new branch: refund-eligible cancel, PENDING-refund-rejected, terminal-state-rejected, not-found-rejected, plain-cancel-rejected-on-paid-orders, duplicate-refund-rejected. Enumerated in Phase 1 contracts and carried into `/speckit-tasks`. | PASS (to be verified at implementation) |
| IV. The 422 contract is immutable | All new rejections (refund on PENDING, refund on terminal state, plain cancel on paid order) reuse the existing 422 invalid-transition response shape; order-not-found continues to return 404, unchanged. | PASS |
| V. Storage stays thin and in-memory | Refund is a nested Pydantic model on the existing `Order`, stored in the same `store.py` dict. No repository, adapter, or ORM is introduced. | PASS |

No violations. Complexity Tracking is not needed for this feature.

**Cross-cutting risk to flag before implementation**: `app/bulk_cancel.py` calls
`update_status(order_id, UpdateStatusRequest(status=OrderStatus.CANCELLED))`
directly for any cancellable order, with no refunded flag. Once FR-007 (plain
cancel rejected on CONFIRMED/SHIPPED) is implemented inside `update_status`,
bulk-cancelling a CONFIRMED or SHIPPED order will start being rejected by
`update_status` where it previously succeeded — bulk-cancel wasn't in scope
for the `001-cancel-with-refund` spec, so this side effect needs an explicit
decision (e.g., bulk-cancel skips paid orders now, or bulk-cancel gains its
own refunded flag) before `/speckit-tasks`/`/speckit-implement` touch it.

## Project Structure

### Documentation (this feature)

```text
specs/001-cancel-with-refund/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md         # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
│   └── update-status.md
└── tasks.md              # Phase 2 output (/speckit-tasks command — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
app/
├── main.py                    # FastAPI app; no changes expected
├── models.py                  # Order, OrderStatus, UpdateStatusRequest, VALID_TRANSITIONS
│                               #   -> add Refund model; add `refund: Optional[Refund]` to Order;
│                               #      add `refunded: bool = False` to UpdateStatusRequest
├── store.py                   # In-memory dict — no changes expected (Refund lives on Order)
├── order_router.py            # update_status — gains refund-eligibility + refund-recording logic
├── bulk_cancel.py             # Unaffected by this feature directly, but its behavior changes
│                               #   as a side effect (see Cross-cutting risk above) — flagged,
│                               #   not silently patched
└── tests/
    └── test_order_router.py   # New test cases for refund paths (see contracts/update-status.md)
```

**Structure Decision**: Single existing FastAPI project (`app/`). This feature
extends the existing `update_status` endpoint and its request/response models
in place — no new modules, routers, or directories are introduced, consistent
with the constitution's thin-storage and single-source-of-truth principles.

## Complexity Tracking

*No entries — Constitution Check reported no violations.*
