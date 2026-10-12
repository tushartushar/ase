# Phase 0 Research: Refund Order Endpoint

No `NEEDS CLARIFICATION` markers remain in the Technical Context. The
decisions below were resolved during `/speckit-specify` and `/speckit-clarify`
(including the FR-002/FR-007 idempotency conflict) and are recorded here for
traceability into design.

## Decision: Idempotency check runs before `update_status`, not inside it

**Rationale**: `update_status`'s existing terminal-state guard rejects any
second transition attempt on an already-CANCELLED order with 422 — correct
for plain re-cancellation, but wrong for a legitimate idempotent replay,
which must return the *original* success response (FR-002). Teaching
`update_status` itself about idempotency keys would couple a cross-cutting
HTTP concern (replay detection) into the state-machine function whose only
job is enforcing valid transitions. Instead, the new endpoint reads
`order.refund` before calling `update_status`: if a refund already exists
and its stored `idempotency_key` matches the incoming header, the endpoint
returns that stored result directly — no call to `update_status` happens at
all for a genuine replay.

**Alternatives considered**:
- Push idempotency matching into `update_status` — rejected: conflates two
  concerns (valid state transition vs. request replay detection) in the one
  function constitution Principle I designates as the state machine's
  single source of truth, making it harder to verify by reading.
- A separate idempotency-key-to-response cache/store — rejected: adds a
  second store to keep in sync with `orders`, violating Principle V's thin-
  storage requirement, for no benefit since the refund record already
  contains everything needed to reconstruct the response.

## Decision: `update_status` still creates the `Refund`, now stamping `refund_id` and `idempotency_key`

**Rationale**: Constitution Principle I requires all `order.status`
mutations — and, by extension, the `Refund` object created alongside a
cancel-with-refund transition — to happen inside `update_status`. Rather
than have the new endpoint mutate the order's `refund` field directly after
calling `update_status` (which would be a second, un-audited write path),
`UpdateStatusRequest` gains an optional `idempotency_key` field that
`update_status` passes through when constructing the `Refund`, alongside a
server-generated `refund_id` (via `uuid4()`, the same pattern already used
for order IDs).

**Alternatives considered**:
- New endpoint patches `refund_id`/`idempotency_key` onto the order after
  calling `update_status` — rejected: introduces a second, un-reviewed
  mutation of `store.orders` outside `update_status`, against the spirit of
  Principle I even though not its literal text (which only names `status`).

## Decision: Response model exposes only `refund_id`/`amount`/`status`

**Rationale**: Constitution Principle VI treats the published
`api/refund.openapi.yaml` as the binding external contract; its 200 response
schema declares exactly `refund_id`, `amount`, `status`. The internal
`Refund` model additionally carries `refunded_at` and `idempotency_key` for
this feature's own bookkeeping — those must not leak into the response, so
a dedicated `RefundResponse` model is introduced rather than returning the
internal `Refund`/`Order` objects directly.

**Alternatives considered**:
- Return the full `Order` (as the existing `PATCH /status` endpoint does) —
  rejected: violates Principle VI by returning a shape the published
  contract doesn't declare.

## Decision: New route lives in `order_router.py`, not a new module

**Rationale**: The endpoint is, internally, another way to reach the same
cancel-with-refund transition `update_status` already implements. Keeping it
in the same file as `update_status` makes Principle I's "single source of
truth" claim easy to verify by reading one file, rather than tracing a call
across modules.

**Alternatives considered**:
- A new `refund_router.py` mirroring `bulk_cancel.py`'s pattern — rejected:
  `bulk_cancel.py` is a genuinely separate *operation* (bulk, best-effort);
  this endpoint is a single-order alternate entry point to the exact same
  transition, closer in nature to `update_status` itself than to bulk-cancel.

## Governance note carried into the plan

`.specify/memory/constitution.md` contains a Principle VI not present at the
project's last recorded ratification (v1.0.0). This research treats it as
binding since it is present in the file, but the plan flags the missing
amendment record as a governance gap to close via `/speckit-constitution`,
separately from this feature's implementation. (Resolved: ratified as
v1.1.0 on 2026-07-25.)

## Decision (plan amendment, 2026-07-25): Schemathesis proves contract conformance; hand-written tests are reclassified

**Rationale**: Constitution v1.2.0 added Principle VII, which forbids
treating hand-written `TestClient` assertions — authored by the same agent
that implemented the endpoint — as proof that a Principle VI contract-bound
endpoint conforms to its contract. `POST /orders/{id}/refund`'s existing
test suite (`test_order_router.py`, from the original `/speckit-tasks` pass)
is exactly that kind of test. Rather than delete it, this amendment adds a
separate Schemathesis suite (`test_refund_contract.py`) that loads
`api/refund.openapi.yaml` directly and fuzzes the running app against it —
an independent, schema-driven mechanism that doesn't share the implementer's
assumptions. The existing hand-written tests are kept, reclassified as
coverage of internal business logic (e.g., that a replay returns the exact
original `refund_id`, that the amount equals the order total) — behavior
the OpenAPI schema itself has no way to express, since it only describes
shapes and status codes, not stateful business rules.

**What Schemathesis actually checks here**: Since `api/refund.openapi.yaml`
declares no request body and an untyped `{id}` path parameter, most
generated cases will hit the 404 (unknown order) or 422 (missing/malformed
`Idempotency-Key`) paths rather than the 200 path — that's expected and
correct. Schemathesis's default checks (no 500s, response shape matches the
declared schema, only declared status codes are ever returned) are the right
scope for *contract* conformance; they intentionally don't and can't prove
business-logic correctness like idempotent-replay behavior, which is what
the hand-written suite is now scoped to.

**Alternatives considered**:
- Delete the hand-written tests entirely once Schemathesis is added —
  rejected: Principle III still requires happy-path/failure-mode coverage
  of new behavior in general, and business-logic correctness (e.g., replay
  returning the *same* `refund_id`) is something only a stateful,
  hand-written test can check; Schemathesis has no concept of "call this
  endpoint twice and compare."
- Have Schemathesis target the FastAPI app's own auto-generated
  `/openapi.json` instead of `api/refund.openapi.yaml` — rejected: Principle
  VI names the published contract file as the source of truth; fuzzing the
  app's self-reported schema would just check the app against itself,
  proving nothing about conformance to the actual published contract.
