# Contract: `POST /orders/{id}/refund`

Per constitution Principle VI ("External contracts are binding"), this
endpoint's external HTTP surface is governed by `api/refund.openapi.yaml`,
reproduced and annotated here for planning purposes. Any implementation
divergence from the OpenAPI file is a defect, not a design choice available
to `/speckit-tasks`/`/speckit-implement`.

## Source contract (`api/refund.openapi.yaml`)

```yaml
openapi: 3.1.0
paths:
  /orders/{id}/refund:
    post:
      operationId: refundOrder
      parameters:
        - name: id
          in: path
          required: true
          schema: { type: string }
        - name: Idempotency-Key
          in: header
          required: true
          schema: { type: string, format: uuid }
      responses:
        '200':
          description: Refund issued
          content:
            application/json:
              schema:
                type: object
                properties:
                  refund_id: { type: string }
                  amount: { type: number }
                  status: { type: string, enum: [succeeded] }
                required: [refund_id, amount, status]
        '422':
          description: Order is not in a refundable state
        '404':
          description: Order not found
```

## Request

```
POST /orders/{id}/refund
Idempotency-Key: <uuid>
```

No request body — the OpenAPI file declares none, consistent with FR-008
(full-refund-only, no caller-supplied amount).

## Responses

| Scenario | Status | Body |
|---|---|---|
| Fresh refund on a refundable order (CONFIRMED/SHIPPED) | 200 | `{"refund_id": "...", "amount": <order total>, "status": "succeeded"}` |
| Replay: same `Idempotency-Key` on an already-refunded order | 200 | Identical body to the original refund's response — no new refund created (FR-002, FR-009) |
| Order not in a refundable state (PENDING, DELIVERED, CANCELLED-with-mismatched-key) | 422 | FastAPI standard validation error shape |
| Order ID not found | 404 | `{"detail": "Order not found"}` (existing shape) |
| `Idempotency-Key` header missing or not a valid UUID | 422 | FastAPI standard validation error shape (built-in header validation) |

## Notes for implementation (not part of the external contract)

- Internally implemented as a thin wrapper: an idempotency-key match check,
  then a delegated call to `update_status(order_id, UpdateStatusRequest(status=CANCELLED, refunded=True, idempotency_key=...))`.
  See [data-model.md](../data-model.md)'s Endpoint Decision Table for the
  full branch matrix.
- The 404 and generic-422 shapes are existing `update_status` behavior,
  reused unchanged — this contract file does not introduce a new error
  format.

## Contract-conformance proof (Principle VII, added 2026-07-25)

`../../../api/refund.openapi.yaml` (the same file reproduced above) is the
literal input to a Schemathesis suite (`app/tests/test_refund_contract.py`)
that fuzzes this endpoint and checks the response against this schema —
that suite, not hand-written assertions, is what proves this contract file
and the running code agree. See research.md's "Schemathesis proves contract
conformance" decision for what that suite does and doesn't check.
