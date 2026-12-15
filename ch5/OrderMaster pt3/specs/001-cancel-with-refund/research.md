# Phase 0 Research: Cancel Order With Refund

No `NEEDS CLARIFICATION` markers remain in the Technical Context — this is a
small extension to an existing, already-decided stack (Python/FastAPI/pytest,
in-memory dict). The decisions below were resolved during `/speckit-specify`
and `/speckit-clarify` and are recorded here for traceability into design.

## Decision: Refund is a record, not a payment-processor call

**Rationale**: The constitution explicitly excludes external integrations
(payment, inventory, email). A "real" refund would require calling out to a
payment gateway, which is out of scope and would require a constitution
amendment first. Recording the refund (amount + timestamp) satisfies the
feature's intent — knowing an order was refunded and for how much — without
adding an external dependency.

**Alternatives considered**:
- Real payment gateway integration — rejected: requires a constitution
  amendment (Principle II) and adds an external dependency this project
  deliberately avoids.

## Decision: Refund lives as a field on `Order`, not a new store/table

**Rationale**: Constitution Principle V requires storage to stay thin —
no repository interfaces, adapters, or ORMs in anticipation of a future
database. Since there's already an in-memory `Order` dict, the simplest
representation is a nested `Refund` model embedded on `Order`.

**Alternatives considered**:
- A separate `refunds: dict[str, Refund]` store keyed by order ID — rejected:
  adds a second store to keep in sync with `orders` for no benefit, since
  refunds have a strict 1:1, never-overwritten relationship to their order.

## Decision: Refund eligibility and recording both live inside `update_status`

**Rationale**: Constitution Principle I requires all status transitions to
happen exclusively through `update_status` in `app/order_router.py`. Since
cancelling with a refund is still a transition to CANCELLED, the refund
eligibility check (FR-001, FR-003, FR-004, FR-007) and refund recording
(FR-002) are implemented as part of that same function, extending
`UpdateStatusRequest` with a `refunded: bool = False` field rather than adding
a second endpoint or a parallel code path.

**Alternatives considered**:
- A separate `POST /orders/{id}/refund` endpoint — rejected: would create a
  second place where `order.status` can become CANCELLED, violating
  Principle I's single-source-of-truth requirement.

## Decision: Refund requests use the existing 422 invalid-transition shape

**Rationale**: Constitution Principle IV treats the 422 status code and
FastAPI's standard validation error shape as an immutable public contract.
Rejecting a refund request on a PENDING or terminal-state order is framed as
"this transition is not currently allowed," reusing the exact response shape
already used for other invalid transitions, rather than inventing a new error
format.

**Alternatives considered**:
- A distinct error code/shape for refund-specific rejections (e.g., 409) —
  rejected: would violate the immutable-422-contract principle for what is,
  functionally, still an invalid-transition case.

## Open item carried into Phase 1 (not a research unknown, a scope risk)

`app/bulk_cancel.py` will be affected as a side effect of FR-007 (see plan.md
"Cross-cutting risk to flag before implementation"). This is not resolved
here because it is out of the `001-cancel-with-refund` feature's stated
scope — it's flagged for an explicit decision before `/speckit-tasks` turns
it into implementation work.
