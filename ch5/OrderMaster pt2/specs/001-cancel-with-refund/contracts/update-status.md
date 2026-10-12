# Contract: `PATCH /orders/{order_id}/status` (extended)

This is the existing endpoint (`app/order_router.py::update_status`),
extended to carry an optional `refunded` flag. No new endpoint is introduced —
see research.md "Decision: Refund eligibility and recording both live inside
`update_status`".

Naming note: `refunded` is the boolean request flag on `UpdateStatusRequest`;
`refund` (in the response body) is the resulting nested record on `Order`.
These are deliberately distinct names.

## Request

```
PATCH /orders/{order_id}/status
Content-Type: application/json

{
  "status": "CANCELLED",
  "refunded": true
}
```

`refunded` is optional and defaults to `false` (fully backward compatible with
existing callers that never set it, for every transition except cancelling a
CONFIRMED/SHIPPED order — see the breaking-change note below).

## Responses

| Scenario | Status | Body (shape) |
|---|---|---|
| Order not found | 404 | `{"detail": "Order not found"}` (existing shape, unchanged) |
| Plain cancel (`refunded` omitted/false) from PENDING | 200 | `Order` with `status: "CANCELLED"`, `refund: null` |
| Plain cancel (`refunded` omitted/false) from CONFIRMED/SHIPPED | 422 | Standard FastAPI validation error shape (existing), detail explains a paid order requires the refund path |
| Cancel-with-refund (`refunded: true`) from CONFIRMED/SHIPPED | 200 | `Order` with `status: "CANCELLED"`, `refund: {"amount": <order total>, "refunded_at": <ISO 8601>}` |
| Cancel-with-refund (`refunded: true`) from PENDING | 422 | Standard FastAPI validation error shape, detail explains PENDING orders aren't refund-eligible |
| Any cancel attempt (`refunded` true or false) from DELIVERED/CANCELLED | 422 | Standard FastAPI validation error shape (existing terminal-state behavior, unchanged) |
| Any non-CANCELLED target status | 200/422 per existing `VALID_TRANSITIONS` rules | unchanged — `refunded` has no effect |

## Breaking-change note (flagged, not hidden)

Prior to this feature, `PATCH .../status {"status": "CANCELLED"}` succeeded
unconditionally from any non-terminal status. After this feature, that same
call fails with 422 when the order is CONFIRMED or SHIPPED — the caller must
add `"refunded": true` to cancel a paid order. This was an explicit decision
made during `/speckit-clarify` (see spec.md Clarifications, 2026-07-16) to
close the gap where a paid order could be cancelled with no refund record.

`app/bulk_cancel.py` calls this endpoint's underlying function without the
refunded flag today and will start hitting the 422 case for CONFIRMED/SHIPPED
orders — see plan.md's "Cross-cutting risk" note. This must be resolved
explicitly (not silently patched) before implementation.

## Example: cancel-with-refund success

```
PATCH /orders/abc123/status
{"status": "CANCELLED", "refunded": true}

200 OK
{
  "id": "abc123",
  "customer_name": "Alice",
  "items": [{"product": "Widget", "quantity": 2, "unit_price": 9.99}],
  "status": "CANCELLED",
  "created_at": "2026-07-16T10:00:00Z",
  "updated_at": "2026-07-16T10:05:00Z",
  "refund": {"amount": 19.98, "refunded_at": "2026-07-16T10:05:00Z"}
}
```

## Example: plain cancel rejected on a paid order

```
PATCH /orders/abc123/status
{"status": "CANCELLED"}

422 Unprocessable Entity
{
  "detail": "Cannot cancel a CONFIRMED order without a refund. Set refunded: true to cancel with a refund, or this transition is not allowed."
}
```

(Exact detail wording is an implementation choice for `/speckit-tasks`; the
status code and general validation-error shape are the contract.)
