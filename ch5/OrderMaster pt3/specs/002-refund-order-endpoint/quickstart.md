# Quickstart: Refund Order Endpoint

Validates the feature end-to-end once implemented. See
[contracts/refund-order.md](contracts/refund-order.md) for the full
request/response contract and [data-model.md](data-model.md) for the
extended `Refund` shape.

## Prerequisites

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Scenario 1: Refund a confirmed order (User Story 1)

```bash
ORDER_ID=$(curl -s -X POST http://localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"customer_name": "Alice", "items": [{"product": "Widget", "quantity": 2, "unit_price": 9.99}]}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")

curl -s -X PATCH http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CONFIRMED"}' > /dev/null

KEY=$(python3 -c "import uuid; print(uuid.uuid4())")
curl -s -X POST http://localhost:8000/orders/$ORDER_ID/refund \
  -H "Idempotency-Key: $KEY"
```

**Expected**: 200, body `{"refund_id": "...", "amount": 19.98, "status": "succeeded"}`.

## Scenario 2: Replay with the same Idempotency-Key (User Story 1, AC2)

```bash
# Same $ORDER_ID and $KEY as Scenario 1
curl -s -X POST http://localhost:8000/orders/$ORDER_ID/refund \
  -H "Idempotency-Key: $KEY"
```

**Expected**: 200, body identical to Scenario 1's response (same `refund_id`).

## Scenario 3: Refund rejected on a PENDING order (User Story 2)

```bash
PID=$(curl -s -X POST http://localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"customer_name": "Bob", "items": [{"product": "Gadget", "quantity": 1, "unit_price": 5}]}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")

curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/orders/$PID/refund \
  -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')"
```

**Expected**: `422`.

## Scenario 4: Different Idempotency-Key on an already-refunded order

```bash
# Using $ORDER_ID from Scenario 1, a fresh key
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/orders/$ORDER_ID/refund \
  -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')"
```

**Expected**: `422` — the order is already CANCELLED with a different key on
record, so it falls through to the existing terminal-state rejection.

## Scenario 5: Missing order / missing header

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/orders/no-such-id/refund \
  -H "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')"
# Expected: 404

curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8000/orders/$ORDER_ID/refund
# Expected: 422 (missing required Idempotency-Key header)
```

## Automated validation

Two tiers, per constitution Principle VII (v1.2.0):

**Contract conformance** (proves the endpoint matches `api/refund.openapi.yaml`):

```bash
source .venv/bin/activate
python -m pytest app/tests/test_refund_contract.py
```

**Internal business logic** (idempotent replay, refund amount correctness —
scenarios 1–5 above; equivalent hand-written `TestClient` tests already
exist in `app/tests/test_order_router.py`, kept per Principle VII's
carve-out for internal-logic coverage, not as contract proof):

```bash
python -m pytest app/tests/ --cov=app --cov-branch --cov-report=term-missing
```

**Expected**: Schemathesis suite reports no failures (no 500s, no
schema/status-code violations); 100% branch coverage on `app/order_router.py`
and `app/models.py` from the hand-written suite.
