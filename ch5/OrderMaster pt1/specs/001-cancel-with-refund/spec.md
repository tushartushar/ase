# Feature Specification: Cancel Order With Refund

**Feature Branch**: `001-cancel-with-refund`

**Created**: 2026-07-16

**Status**: Draft

**Input**: User description: "an order can be canceled with refund."

## Clarifications

### Session 2026-07-16

- Q: The spec (FR-006) currently keeps plain cancel-without-refund available on CONFIRMED/SHIPPED orders too, meaning someone could cancel a paid order and never record a refund. Should that still be allowed? → A: Require refund on paid orders — cancelling a CONFIRMED or SHIPPED order must always go through the refund path; plain cancel-without-refund is only available from PENDING.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Cancel a paid order and record its refund (Priority: P1)

A customer or support agent cancels an order that has already been confirmed
(or shipped), and the system records that the order's full amount is owed
back to the customer as part of cancelling it.

**Why this priority**: This is the entire feature — without it, cancellation
and refund tracking don't exist as a combined action.

**Independent Test**: Can be fully tested by creating an order, advancing it
to CONFIRMED, cancelling it with a refund request, and verifying the order is
CANCELLED and carries a refund record for the full order amount.

**Acceptance Scenarios**:

1. **Given** an order in CONFIRMED status, **When** it is cancelled with a
   refund request, **Then** the order moves to CANCELLED and a refund record
   is stored on the order showing the full order total and the time the
   refund was recorded.
2. **Given** an order in SHIPPED status, **When** it is cancelled with a
   refund request, **Then** the order moves to CANCELLED and a refund record
   is stored on the order showing the full order total and the time the
   refund was recorded.
3. **Given** an order that already has a refund recorded, **When** its status
   or refund record is inspected, **Then** the refund amount always equals
   the full order total at the time of cancellation.

---

### User Story 2 - Reject refund requests on orders that were never paid, and require refund on orders that were (Priority: P2)

A customer or support agent attempts to cancel-with-refund an order that is
still PENDING (i.e., no payment is presumed captured yet). The system rejects
the refund request rather than silently fabricating a refund for money that
was never taken. Conversely, a plain cancel-without-refund attempt on a
CONFIRMED or SHIPPED order (payment presumed captured) is rejected, so a paid
order can never be cancelled without its refund being recorded.

**Why this priority**: Prevents incorrect refund records from being created
for unpaid orders, and prevents captured payment from going unrecorded when a
paid order is cancelled — both misrepresent the order's financial history.
Slightly lower priority than Story 1 because these are guard rails on top of
the core flow.

**Independent Test**: Can be fully tested by (a) creating an order (which
starts in PENDING), attempting to cancel it with a refund request, and
verifying the request is rejected with no refund record created; and (b)
advancing an order to CONFIRMED, attempting a plain cancel without a refund
request, and verifying that request is also rejected.

**Acceptance Scenarios**:

1. **Given** an order in PENDING status, **When** cancellation with a refund
   request is attempted, **Then** the request is rejected and the order
   remains in PENDING with no refund record.
2. **Given** an order in PENDING status, **When** it is cancelled without
   requesting a refund (the existing plain-cancel behavior), **Then** the
   order moves to CANCELLED with no refund record, unchanged from current
   behavior.
3. **Given** an order in CONFIRMED or SHIPPED status, **When** a plain cancel
   without a refund request is attempted, **Then** the request is rejected
   and the order remains in its current status — cancelling a paid order
   always requires the refund path.

---

### User Story 3 - Prevent duplicate or out-of-sequence refunds (Priority: P3)

The system prevents a refund from being recorded more than once for the same
order, and prevents refund requests on orders that are already in a terminal
state (DELIVERED or CANCELLED).

**Why this priority**: Data-integrity guard rail. Lower priority than Stories
1–2 because it only matters once the core flow and the PENDING guard already
exist.

**Independent Test**: Can be fully tested by cancelling an order with a
refund once, then attempting to cancel-with-refund the same (now CANCELLED)
order again, and verifying the second request is rejected.

**Acceptance Scenarios**:

1. **Given** an order that is already CANCELLED (with or without a prior
   refund), **When** cancellation with a refund request is attempted again,
   **Then** the request is rejected — consistent with the existing rule that
   terminal states accept no further transitions.
2. **Given** an order that is DELIVERED, **When** cancellation with a refund
   request is attempted, **Then** the request is rejected, consistent with
   DELIVERED being terminal.

---

### Edge Cases

- What happens when a refund is requested on an order that doesn't exist?
  The request is rejected the same way other operations on a missing order
  ID are rejected today (order-not-found).
- What happens when a refund is requested on an order already in a terminal
  state? Rejected — see User Story 3.
- What happens when a refund is requested on a PENDING order? Rejected — see
  User Story 2.
- What happens to an order's `items`/total if it's edited after cancellation?
  Out of scope — orders have no post-cancellation edit capability today, and
  this feature does not add one.
- What happens when a plain cancel (no refund request) is attempted on a
  CONFIRMED or SHIPPED order? Rejected — see User Story 2; a paid order can
  only be cancelled through the refund path.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST allow cancelling an order that is in CONFIRMED or
  SHIPPED status with an accompanying refund request.
- **FR-002**: When an order is cancelled with a refund request, the system
  MUST record a refund of the full order total (the sum of each item's
  quantity × unit price) against that order, along with the time the refund
  was recorded.
- **FR-003**: System MUST reject a refund request on an order that is in
  PENDING status, leaving the order and its status unchanged.
- **FR-004**: System MUST reject a refund request on an order that is already
  in a terminal state (DELIVERED or CANCELLED), consistent with the existing
  rule that terminal states accept no further transitions.
- **FR-005**: System MUST reject a refund request on an order ID that does
  not exist, consistent with how other operations handle missing orders.
- **FR-006**: System MUST continue to support cancelling an order without a
  refund request only from PENDING status; this is the sole status where
  plain cancel-without-refund remains available.
- **FR-007**: System MUST reject a plain cancel-without-refund request on an
  order in CONFIRMED or SHIPPED status — a paid order can only be cancelled
  by going through the refund path (FR-001), never through plain cancel.
  This is a deliberate change from prior behavior, where plain cancel was
  available from any non-terminal status.
- **FR-008**: A refund record, once created for an order, MUST NOT be
  overwritten or duplicated by a subsequent refund request against the same
  order.
- **FR-009**: The system MUST NOT initiate any real transfer of money to a
  customer as part of this feature — a refund here is a record of an amount
  owed/issued, not a call to a payment processor.

### Key Entities

- **Refund**: Represents that an order's payment is being reversed as part
  of cancellation. Attributes: the refunded amount (equal to the order
  total), and the timestamp the refund was recorded. Belongs to exactly one
  order.
- **Order** (existing entity): Gains an optional association to a Refund,
  present only when the order was cancelled with a refund request.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A CONFIRMED or SHIPPED order can be cancelled with a refund
  recorded in a single request.
- **SC-002**: 100% of refund records created match the full order total —
  no partial or incorrect amounts are ever recorded.
- **SC-003**: 0% of refund requests succeed against PENDING, DELIVERED, or
  already-CANCELLED orders — every such request is rejected.
- **SC-004**: Anyone reviewing a cancelled order can determine, without
  external records, whether and when a refund was recorded for it.
- **SC-005**: 100% of orders that reach CANCELLED from CONFIRMED or SHIPPED
  carry a refund record — it is impossible for a paid order to end up
  CANCELLED without one.

## Assumptions

- "Refund" in this system is a record of an amount owed/issued back to the
  customer, not an integration with a real payment processor — this project's
  constitution excludes external payment integrations, so no money actually
  moves as part of this feature.
- Refunds are only meaningful once payment is presumed captured, which this
  spec treats as true starting at CONFIRMED; PENDING orders are treated as
  not yet paid and therefore not refund-eligible.
- Only full refunds (100% of the order total) are supported; partial refunds
  are out of scope for this feature.
- The existing plain cancel-without-refund path continues to work exactly as
  it does today only for PENDING orders. For CONFIRMED and SHIPPED orders,
  this is a deliberate breaking change from current behavior: plain cancel
  (transitioning straight to CANCELLED with no refund) is no longer permitted
  once payment is presumed captured — those orders must go through the
  refund path to be cancelled.
