# OrderMaster

Minimal order-processing REST API built with FastAPI. Demonstrates a state-machine-driven workflow: orders move through `PENDING → CONFIRMED → SHIPPED → DELIVERED` (or `CANCELLED`).

## Setup

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Interactive docs available at http://localhost:8000/docs.

## State Machine

```
PENDING ──► CONFIRMED ──► SHIPPED ──► DELIVERED
   │              │           │
   └──────────────┴───────────┴──► CANCELLED
```

Terminal states (`DELIVERED`, `CANCELLED`) accept no further transitions.

## API

### Create an order
```bash
curl -s -X POST http://localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{
    "customer_name": "Alice",
    "items": [{"product": "Widget", "quantity": 2, "unit_price": 9.99}]
  }' | jq
```

### List orders (optional `?status=PENDING` filter)
```bash
curl -s http://localhost:8000/orders | jq
curl -s "http://localhost:8000/orders?status=PENDING" | jq
```

### Get a single order
```bash
curl -s http://localhost:8000/orders/<id> | jq
```

### Advance status
```bash
curl -s -X PATCH http://localhost:8000/orders/<id>/status \
  -H "Content-Type: application/json" \
  -d '{"status": "CONFIRMED"}' | jq
```

### Cancel with refund

A CONFIRMED or SHIPPED order (payment presumed captured) can only be
cancelled by requesting a refund, via `"refunded": true`. This records the
full order total and a timestamp on the order — it does not call out to a
real payment processor. A PENDING order (nothing captured yet) can still be
cancelled without a refund.

```bash
curl -s -X PATCH http://localhost:8000/orders/<id>/status \
  -H "Content-Type: application/json" \
  -d '{"status": "CANCELLED", "refunded": true}' | jq
```

**Breaking change**: cancelling a CONFIRMED/SHIPPED order without
`"refunded": true` now returns 422 — a paid order can no longer be
plain-cancelled with no refund recorded.

### Refund an order (dedicated endpoint)

`POST /orders/<id>/refund` is a dedicated, idempotent alternative to
`PATCH /orders/<id>/status` with `"refunded": true` — same underlying
behavior (a CONFIRMED/SHIPPED order is cancelled and its full total
recorded as a refund), matching `api/refund.openapi.yaml`. Requires an
`Idempotency-Key` header (a UUID); repeating the same key returns the
original result rather than creating a second refund.

```bash
curl -s -X POST http://localhost:8000/orders/<id>/refund \
  -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')" | jq
```

### Invalid transition (returns 422)
```bash
# Cannot skip from PENDING straight to DELIVERED
curl -s -X PATCH http://localhost:8000/orders/<id>/status \
  -H "Content-Type: application/json" \
  -d '{"status": "DELIVERED"}' | jq
```

### Delete an order
```bash
curl -s -X DELETE http://localhost:8000/orders/<id>
```

### Health check
```bash
curl -s http://localhost:8000/health
```
