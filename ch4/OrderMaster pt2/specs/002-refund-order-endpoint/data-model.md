# Phase 1 Data Model: Refund Order Endpoint

## Refund (existing — extended)

Embedded on an `Order`; never stored independently. `001-cancel-with-refund`
introduced `amount` and `refunded_at`; this feature adds the two fields
below.

| Field | Type | Notes |
|---|---|---|
| `amount` | float | unchanged — equal to `order.total` at cancellation time |
| `refunded_at` | datetime (UTC) | unchanged |
| `refund_id` | str | **new.** Server-generated (`uuid4()`), same pattern as `Order.id`. Always set whenever a `Refund` is created, regardless of which endpoint triggered it. |
| `idempotency_key` | Optional[str] | **new.** `None` when the refund was created via the existing `PATCH /orders/{id}/status` (`refunded: true`) path, which carries no idempotency key. Set to the caller-supplied `Idempotency-Key` header value when created via the new `POST /orders/{id}/refund` endpoint. |

**Validation rules** (in addition to `001-cancel-with-refund`'s existing
rules):
- `refund_id` MUST be unique per refund (in practice, per order, since only
  one `Refund` ever exists per order).
- `idempotency_key`, when present, is used only for exact-match replay
  detection (FR-009) — it is never validated for uniqueness across orders.

## Order (existing — no new fields)

No changes. `Order.refund: Optional[Refund]` (from `001-cancel-with-refund`)
is reused as-is; its `Refund` payload just carries two more fields now.

## UpdateStatusRequest (existing — extended)

| Field | Type | Notes |
|---|---|---|
| `status` | OrderStatus | unchanged |
| `refunded` | bool = False | unchanged (from `001-cancel-with-refund`) |
| `idempotency_key` | Optional[str] = None | **new.** Passed through by the new refund endpoint when delegating to `update_status`; has no effect unless `status == CANCELLED and refunded == True`, in which case it is stamped onto the created `Refund`. Ignored (stays `None`) for calls from the existing `PATCH /status` endpoint, which doesn't collect it. |

## RefundResponse (new)

The response body for `POST /orders/{id}/refund`, matching
`api/refund.openapi.yaml`'s 200 schema exactly — intentionally narrower than
the internal `Refund` model.

| Field | Type | Notes |
|---|---|---|
| `refund_id` | str | From `Order.refund.refund_id` |
| `amount` | float | From `Order.refund.amount` |
| `status` | Literal["succeeded"] | Always `"succeeded"` on a 200 response; there is no other success value |

## Endpoint Decision Table

For `POST /orders/{id}/refund`, given the `Idempotency-Key` header:

| Order state | Existing `order.refund`? | Key matches stored key? | Result |
|---|---|---|---|
| order not found | — | — | 404 (existing `update_status`/lookup behavior) |
| missing `Idempotency-Key` header | — | — | 422 (FastAPI required-header validation) |
| PENDING | no | — | 422 (`update_status` PENDING-refund rejection, FR-004/FR-006) |
| CONFIRMED or SHIPPED | no | — | 200, new `Refund` created via `update_status`, `refund_id`/`idempotency_key` stamped |
| CONFIRMED or SHIPPED | n/a (can't have a refund pre-cancellation) | — | same as above — a non-CANCELLED order never has `order.refund` set |
| CANCELLED (has refund) | yes | yes | 200, stored result returned directly — `update_status` NOT called |
| CANCELLED (has refund) | yes | no | 422 (`update_status` terminal-state rejection, existing behavior) |
| DELIVERED | no | — | 422 (`update_status` terminal-state rejection, existing behavior) |
