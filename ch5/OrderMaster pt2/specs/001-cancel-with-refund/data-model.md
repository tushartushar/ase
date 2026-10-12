# Phase 1 Data Model: Cancel Order With Refund

## Refund (new)

Embedded on an `Order`; never stored independently.

| Field | Type | Notes |
|---|---|---|
| `amount` | float | Equal to `order.total` at the moment of cancellation (sum of `quantity × unit_price` across all items). Always a full refund — no partial-amount field (per spec Assumptions). |
| `refunded_at` | datetime (UTC) | Timestamp the refund was recorded, same clock source as `Order.updated_at`. |

**Validation rules**:
- `amount` MUST equal the order's total at cancellation time; it is derived,
  never supplied by the caller.
- Once set on an order, a `Refund` MUST NOT be replaced or recomputed by a
  later request (FR-008) — the order is CANCELLED (terminal) by the time a
  refund exists, so no further transition can reach it anyway.

## Order (existing — extended)

| Field | Type | Notes |
|---|---|---|
| `id` | str | unchanged |
| `customer_name` | str | unchanged |
| `items` | list[OrderItem] | unchanged |
| `status` | OrderStatus | unchanged |
| `created_at` | datetime | unchanged |
| `updated_at` | datetime | unchanged |
| `refund` | Optional[Refund] | **new.** `None` unless the order was cancelled through the refund path. Present only on CANCELLED orders that went through FR-001/FR-002; absent on all other orders, including PENDING orders cancelled via plain cancel. |

## UpdateStatusRequest (existing — extended)

| Field | Type | Notes |
|---|---|---|
| `status` | OrderStatus | unchanged |
| `refunded` | bool = False | **new.** Only meaningful when `status == CANCELLED`. `True` requests the refund path (FR-001/FR-002); `False` (default) requests plain cancel, which now succeeds only from PENDING (FR-006) and is rejected from CONFIRMED/SHIPPED (FR-007). |

## State / Eligibility Table

Derived directly from the spec's functional requirements — this is the
decision table `update_status` must implement for `status == CANCELLED`:

| Current status | `refunded=False` (plain cancel) | `refunded=True` (cancel-with-refund) |
|---|---|---|
| PENDING | 200 → CANCELLED, `refund=None` (FR-006) | 422 rejected (FR-003) |
| CONFIRMED | 422 rejected (FR-007) | 200 → CANCELLED, `refund` recorded (FR-001/FR-002) |
| SHIPPED | 422 rejected (FR-007) | 200 → CANCELLED, `refund` recorded (FR-001/FR-002) |
| DELIVERED | 422 rejected (existing terminal-state rule) | 422 rejected (FR-004) |
| CANCELLED | 422 rejected (existing terminal-state rule) | 422 rejected (FR-004) |
| *(order not found)* | 404 (existing) | 404 (FR-005) |

All non-CANCELLED target statuses are unaffected by this feature; `refunded`
is ignored (or should be `False`) for any `status` other than `CANCELLED`,
since it only has meaning as part of cancellation. Note the deliberate
naming distinction: `refunded` is the request flag on `UpdateStatusRequest`;
`refund` is the resulting nested record on `Order`.
