# Feature Specification: Refund Order Endpoint

**Feature Branch**: `002-refund-order-endpoint`

**Created**: 2026-07-25

**Status**: Draft

**Input**: User description: "use api/refund.openapi.yaml as the specification"

This spec is derived from the OpenAPI contract at `api/refund.openapi.yaml`,
which defines a dedicated `POST /orders/{id}/refund` endpoint. That contract
is treated here as the authoritative description of desired behavior; this
document translates it into user-facing intent (WHAT/WHY), while flagging
where it conflicts with decisions already made for this project.

## Clarifications

### Session 2026-07-25

- Q: The OpenAPI contract returns 409 for "order not refundable," but the
  constitution treats 422 as immutable and every existing endpoint uses
  422. Which should this endpoint use? → A: 422, matching the codebase —
  a deliberate, documented deviation from the OpenAPI file as given.
- Q: The constitution requires all order transitions to go through
  `update_status`, and `001-cancel-with-refund` already implemented
  cancel-with-refund as a flag on that endpoint. How should this new
  dedicated endpoint relate to that? → A: Thin wrapper — `POST
  /orders/{id}/refund` internally routes through `update_status`, reusing
  the existing refund logic rather than duplicating it.
- Q: Does this endpoint refund the full order total only, or accept a
  caller-supplied partial amount? → A: Full order total only, consistent
  with `001-cancel-with-refund`.
- Q: FR-002 requires that replaying a request with a previously-used
  idempotency key returns the *original* success result, but FR-007 (thin
  wrapper over `update_status`) would otherwise route a second call straight
  into `update_status`'s existing terminal-state guard, which rejects an
  already-CANCELLED order with 422 — not the original success response. How
  should idempotent replay actually work? → A: Store the idempotency key
  alongside the refund record itself; before delegating to `update_status`,
  check whether the order already has a refund whose stored key matches the
  incoming key, and if so return that stored result directly without calling
  `update_status` again. A *different* key on an already-refunded order
  still falls through to `update_status` and is rejected via the existing
  terminal-state 422.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Issue a refund for an order via a dedicated endpoint (Priority: P1)

An API consumer (a support tool, another backend service, or an operator
acting through one) refunds a specific order by calling a refund-specific
endpoint, rather than the general order-status endpoint, and receives back a
refund identifier, the refunded amount, and a success status.

**Why this priority**: This is the entire feature — without it, there is no
dedicated refund endpoint to call.

**Independent Test**: Can be fully tested by placing an order in a refundable
state, calling the refund endpoint with a fresh Idempotency-Key, and
verifying the response contains a refund ID, the correct amount, and a
"succeeded" status.

**Acceptance Scenarios**:

1. **Given** an order in a refundable state, **When** the refund endpoint is
   called with a valid Idempotency-Key, **Then** the response indicates
   success and includes a refund ID, an amount, and a status of "succeeded".
2. **Given** a refund has already been issued for an order, **When** the
   refund endpoint is called again for the same order using the *same*
   Idempotency-Key, **Then** the system returns the original refund result
   rather than creating a second refund.

---

### User Story 2 - Reject refunds on orders that aren't refundable (Priority: P2)

An API consumer attempts to refund an order that is not currently in a state
that allows refunding, and the system rejects the request rather than
silently succeeding or corrupting the order's data.

**Why this priority**: Prevents incorrect refunds and duplicate/invalid
refund records — a guard rail on top of the core flow.

**Independent Test**: Can be fully tested by attempting a refund on an order
that is not in a refundable state and confirming the request is rejected
with no refund created.

**Acceptance Scenarios**:

1. **Given** an order that is not in a refundable state, **When** the refund
   endpoint is called, **Then** the request is rejected and no refund is
   recorded.
2. **Given** an order ID that does not exist, **When** the refund endpoint is
   called, **Then** the request is rejected consistent with how this system
   handles other operations on missing orders.

---

### Edge Cases

- What happens when the `Idempotency-Key` header is missing? The request
  MUST be rejected — it is a required header per the contract.
- What happens when the refund endpoint is called twice with two
  *different* Idempotency-Keys for the same already-refunded order? Treated
  the same as User Story 2: the order is no longer in a refundable state, so
  the second request is rejected.
- What happens when the refund endpoint is called on an order ID that
  doesn't exist? Rejected — see User Story 2, Acceptance Scenario 2.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST expose a dedicated endpoint to refund a specific
  order by ID, reachable at a distinct URL from the general
  `PATCH /orders/{id}/status` endpoint — callers issuing a refund do not
  need to use the status-update endpoint. (This is a claim about the
  external interface only; see FR-007 for how the endpoint is implemented
  internally.)
- **FR-002**: System MUST require a unique idempotency key on every refund
  request, and MUST treat a repeated request carrying a previously-used key
  (for the same order) as a replay of the original refund rather than a new
  one — no second refund is created, and the original result is returned.
- **FR-003**: On success, the system MUST return a refund identifier, the
  refunded amount, and a status indicating the refund succeeded.
- **FR-004**: System MUST reject a refund request when the target order is
  not in a refundable state, leaving the order and its data unchanged.
- **FR-005**: System MUST reject a refund request on an order ID that does
  not exist, consistent with how other operations handle missing orders.
- **FR-006**: The rejection in FR-004 MUST use HTTP 422, matching this
  codebase's existing immutable rejection contract (constitution Principle
  IV). `api/refund.openapi.yaml` originally specified 409 for this case; the
  contract file has since been updated to 422, so this requirement and the
  source contract are now aligned rather than in tension.
- **FR-007**: This endpoint MUST be implemented as a thin wrapper over the
  existing order-transition mechanism for the *mutating* path: whenever it
  actually needs to change an order's status, it MUST do so by internally
  routing through `update_status` (the same function and refund logic
  `001-cancel-with-refund` already introduced), rather than implementing a
  second, independent way to mutate `order.status`. This preserves
  constitution Principle I without requiring an amendment. (See FR-009 for
  the idempotency check that runs *before* this delegation.)
- **FR-008**: This endpoint MUST refund only the full order total — the
  same full-refund-only behavior `001-cancel-with-refund` already
  established. The `amount` returned in the response reports that computed
  total; the endpoint does not accept a caller-supplied refund amount.
- **FR-009**: Before delegating to `update_status`, the endpoint MUST check
  whether the target order already carries a refund whose stored idempotency
  key matches the incoming `Idempotency-Key`. If it matches, the system MUST
  return that stored refund's result directly (refund identifier, amount,
  status) without calling `update_status` again — satisfying FR-002's replay
  requirement without needing `update_status` itself to know about
  idempotency keys. If the order is already refunded but the incoming key
  does *not* match the stored one, the request MUST fall through to
  `update_status` and be rejected via the existing terminal-state guard
  (422), per FR-006.

### Key Entities

- **Refund**: A record that an order's payment was reversed. Attributes: a
  refund identifier, the refunded amount, a status, and the idempotency key
  that produced it (needed to detect a matching replay per FR-009).
  Associated with exactly one order and exactly one idempotency key.
- **Order** (existing entity): The target of a refund request; must be in a
  "refundable" state for the request to succeed.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An order in a refundable state can be refunded in a single
  request, receiving a refund identifier, amount, and success status.
- **SC-002**: 100% of repeated refund requests using the same idempotency
  key for an already-refunded order return the original refund result
  rather than creating a duplicate.
- **SC-003**: 0% of refund requests succeed against an order that is not in
  a refundable state, or against a missing order ID — every such request is
  rejected.

## Assumptions

- "Refundable state" corresponds to the same set of order statuses already
  established as refund-eligible in this codebase: CONFIRMED or SHIPPED.
  PENDING, DELIVERED, and CANCELLED orders are all non-refundable, matching
  `001-cancel-with-refund`.
- The Idempotency-Key header is caller-generated (a UUID, per the OpenAPI
  schema) and scoped per order — the same key reused for a different order
  is treated as a distinct request, not a replay.
- Because this endpoint is a thin wrapper over `update_status`, issuing a
  refund through it also transitions the order to CANCELLED, exactly as
  `001-cancel-with-refund`'s `refunded: true` flag does today — this
  endpoint is a second door into the same behavior, not a refund
  independent of cancellation.
- The separate-endpoint-vs-wrapper decision (FR-007) is an intentional,
  documented departure from treating the OpenAPI file as prescribing a
  wholly independent implementation; it's resolved in favor of this
  project's existing constitution and prior feature decisions. The
  409-vs-422 question (FR-006) is no longer a deviation — the OpenAPI file
  was updated to 422 after this spec was first drafted.
- The idempotency key must be persisted somewhere reachable from the order
  (e.g., stored on the `Refund` record itself) so that FR-009's matching
  check survives across requests within the process's lifetime — consistent
  with this codebase's existing in-memory-only storage model.
