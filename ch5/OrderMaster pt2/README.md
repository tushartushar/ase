# OrderMaster

Minimal order-processing REST API built with FastAPI. Demonstrates a state-machine-driven workflow: orders move through `PENDING → CONFIRMED → SHIPPED → DELIVERED` (or `CANCELLED`).

## Setup

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Interactive docs available at http://localhost:8000/docs.

All state lives in memory and is lost when the server restarts.

### Optional extras

```bash
pip install -r requirements-agents.txt   # model-backed refund assessment (ORDERMASTER_ASSESSOR=agent)
pip install -r requirements-dev.txt      # contract fuzzing (Schemathesis)
```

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

`tenant_id` is optional and defaults to `"default"`. It matters for refund
requests, which refuse orders belonging to another tenant.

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

### Cancelling a paid order

PATCH no longer issues refunds. A CONFIRMED or SHIPPED order (payment
presumed captured) is cancelled by requesting its refund through
[Request a refund](#request-a-refund). Through PATCH these return 422, with a
message naming `POST /orders/{id}/refund-requests`:

- `{"status": "CANCELLED"}` on a CONFIRMED or SHIPPED order.
- Any request carrying `"refunded": true`, whatever the order's status.

A PENDING order (nothing captured yet) is still cancelled through PATCH:

```bash
curl -s -X PATCH http://localhost:8000/orders/<id>/status \
  -H "Content-Type: application/json" \
  -d '{"status": "CANCELLED"}' | jq
```

### Request a refund

`POST /orders/<id>/refund-requests` is the only way to obtain a refund. Its
published contract is `api/refund-requests.openapi.yaml`. A refunded order
moves to CANCELLED, and a refund record (amount, ground, reply, timestamp,
refund ID) is stored on it. No real payment processor is called.

- `X-Tenant-Id` is required. It must name the tenant that owns the order, and
  it is trusted as sent; there is no authentication.
- `Idempotency-Key` (a UUID) is optional. Repeating a request with the same
  key returns the earlier outcome without evaluating it again.
- The JSON body is optional. A customer's `message` (and optional `caption`)
  is screened for prompt injection, turned into a structured claim, and
  checked against the tenant's policy before a decision is made. Without a
  message those three steps are skipped.

```bash
curl -s -X POST http://localhost:8000/orders/<id>/refund-requests \
  -H "X-Tenant-Id: default" \
  -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')" \
  -H "Content-Type: application/json" \
  -d '{"message": "It arrived damaged, please refund"}' | jq
```

| Status | Meaning |
|---|---|
| 200 | Refunded: `{"status": "refunded", "refund_id": "...", "amount": 19.98, "ground": "UNASSESSED", "reply": "..."}`. A request for an order that is already refunded returns this same response again, whatever key it carries |
| 202 | Held for review: `{"status": "held", "review_id": "...", "trigger": "..."}`. No refund was issued and the order is unchanged. Triggers are `input_guardrail`, `low_confidence_retrieval`, `assessment_unusable`, `schema_guardrail`, `authorization`, `output_guardrail`, `recommendation`, and `kill_switch` |
| 409 | The `Idempotency-Key` belongs to a request a reviewer rejected: `{"status": "rejected", "review_id": "..."}`. The reviewer's reason is not shown. A new key is evaluated from scratch |
| 404 | Order missing, or owned by a different tenant (the two are indistinguishable) |
| 422 | Missing or blank `X-Tenant-Id`, empty `message`, malformed `Idempotency-Key`, or an order that cannot be refunded: PENDING, DELIVERED, CANCELLED without a refund, or a total below 0.01 |

Every check that can hold a request, the screening of the customer reply
included, runs before any money moves. Held requests wait in the review
queue until a reviewer approves or rejects them (see
[Review held refunds](#review-held-refunds)). Repeating the original request
with the same key then returns the refund (200) or the rejection (409).

A CONFIRMED or SHIPPED order whose total is below 0.01 cannot be refunded,
and PATCH will not cancel it either. It can still move to DELIVERED or be
deleted.

### Refund modes

The environment variable `ORDERMASTER_ASSESSOR` sets the configured rung of
the [allocation ladder](#allocation-ladder). It is read on every request.

| Value | Rung | Behaviour |
|---|---|---|
| `agent` | 4 | A model classifies the customer's message as not received, damaged, or wrong item (100% of the total), or changed mind (80%). A request is held as `assessment_unusable` when the model answers "no ground", when its reply is unusable, when it cites a product that is not on the order, when its ground is impossible for the order's status (for example "not received" on an order that never shipped), or when the request has no message. Needs `requirements-agents.txt` and `ANTHROPIC_API_KEY` |
| `recommend` | 3 | The same path as `agent` through the decision and authorization checks, then held as `recommendation` with the proposed ground, amount and reasoning. No reply is written and nothing is paid until a reviewer approves. Needs a model, as `agent` does |
| unset or `rules` | 2 | Full order total for any refundable order |
| `off` | 1 | Kill switch: every eligible request is held as `kill_switch`. No model, rule, extraction or retrieval runs. The entry keeps the raw message and a `suspected_injection` flag from the pattern screen |
| anything else | 1 | Same as `off`. Names are case-sensitive, so `RULES` is the kill switch |

### Review held refunds

Reviewers work the queue of held requests. Every call needs `X-Tenant-Id`.
A reviewer sees and acts on that tenant's entries only, and another tenant's
entry returns the same 404 as a missing one. The tenant header is not
authenticated, so this prevents accidents, not deliberate access.

```bash
curl -s http://localhost:8000/review-entries -H "X-Tenant-Id: default" | jq
curl -s -X POST http://localhost:8000/review-entries/<review_id>/approve \
  -H "X-Tenant-Id: default" -H "Content-Type: application/json" -d '{"ground": "DAMAGED"}' | jq
curl -s -X POST http://localhost:8000/review-entries/<review_id>/reject \
  -H "X-Tenant-Id: default" -H "Content-Type: application/json" -d '{"reason": "duplicate claim"}' | jq
```

- **Approve** issues the refund through the order state machine, priced by the
  refund table for the chosen ground. A reviewer never types an amount. On a
  `recommendation` entry the ground may be omitted, and the recommended one is
  used.
- **Reject** records an internal reason. The order is unchanged.
- **Repeats**: repeating the same decision returns the same result and changes
  nothing. Making the other decision on a decided entry returns 409.
- **409** also covers: a ground is required, the entry can only be rejected
  (`input_guardrail`, `authorization`), the ground is impossible for the order,
  the order is already refunded, or the reply was blocked. A 422 means a
  malformed request, or an order that can no longer be refunded.

### Allocation ladder

Each rung is defined in one place, `app/rungs.py`, which names its assessor
and what it does before judging and after all checks. To add a rung or an
assessor, follow `specs/006-refactor-rungs-assessors/contracts/rung-policy.md`.

The rungs rank how much the agent takes part:
`agent` (4) > `recommend` (3) > `rules` (2) > `kill_switch` (1).
`ORDERMASTER_ASSESSOR` sets the configured
rung. At runtime an operator can only move it **down**; moving up needs a
configuration change and a restart, which clears the override.

```bash
curl -s http://localhost:8000/ladder | jq
curl -s -X PUT http://localhost:8000/ladder/override \
  -H "Content-Type: application/json" -d '{"rung": "kill_switch"}' | jq
```

An upward override returns 409. The override is unauthenticated and applies
to this process only. Moving from `recommend` down to `rules` is an intended
capacity fallback: it turns human-reviewed refunds into automatic rule payouts,
so anyone who can reach the endpoint can make that move.

### Bulk cancel

Cancels several orders in one call. Only orders that can be cancelled
without a refund (PENDING) are cancelled. Missing, terminal, CONFIRMED and
SHIPPED orders are listed under `skipped`.

```bash
curl -s -X POST http://localhost:8000/orders/bulk-cancel \
  -H "Content-Type: application/json" \
  -d '{"order_ids": ["<id1>", "<id2>"]}' | jq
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

## Errors

A refused transition returns 422 with `{"detail": "<message>"}`. A malformed
request (missing field, wrong type, missing header) returns FastAPI's
validation error, `{"detail": [{"loc": ..., "msg": ..., "type": ...}]}`.
A missing order returns 404 with `{"detail": "Order not found"}`.

## Testing

```bash
pip install -r requirements-dev.txt pytest pytest-cov
python -m pytest -q --cov=app --cov-branch --cov-report=term-missing
./scripts/fuzz_contracts.sh   # fuzzes every api/*.openapi.yaml against a local server
```

The project requires 100% branch coverage.
