# Quickstart: Cancel Order With Refund

Validates the feature end-to-end once implemented. See
[contracts/update-status.md](contracts/update-status.md) for the full
request/response contract and [data-model.md](data-model.md) for the
`Refund` shape.

## Prerequisites

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Scenario 1: Cancel a confirmed order with a refund (User Story 1)

```bash
# Create an order (starts PENDING)
ORDER_ID=$(curl -s -X POST http://localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"customer_name": "Alice", "items": [{"product": "Widget", "quantity": 2, "unit_price": 9.99}]}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")

# Advance to CONFIRMED
curl -s -X PATCH http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CONFIRMED"}'

# Cancel with refund
curl -s -X PATCH http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CANCELLED", "refunded": true}'
```

**Expected**: 200 response, `status: "CANCELLED"`, `refund.amount == 19.98`,
`refund.refunded_at` present.

## Scenario 2: Refund rejected on a PENDING order (User Story 2)

```bash
ORDER_ID=$(curl -s -X POST http://localhost:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"customer_name": "Bob", "items": [{"product": "Gadget", "quantity": 1, "unit_price": 5}]}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")

curl -s -o /dev/null -w "%{http_code}\n" -X PATCH \
  http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CANCELLED", "refunded": true}'
```

**Expected**: `422`. Order remains PENDING with no refund.

## Scenario 3: Plain cancel rejected on a paid order (User Story 2)

```bash
# Using the CONFIRMED order from Scenario 1's setup (before cancelling it),
# or a fresh order advanced to CONFIRMED:
curl -s -o /dev/null -w "%{http_code}\n" -X PATCH \
  http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CANCELLED"}'
```

**Expected**: `422` — a CONFIRMED/SHIPPED order can no longer be
plain-cancelled; `refunded: true` is required.

## Scenario 4: Duplicate refund rejected (User Story 3)

```bash
# Repeat the exact cancel-with-refund call from Scenario 1 a second time
curl -s -o /dev/null -w "%{http_code}\n" -X PATCH \
  http://localhost:8000/orders/$ORDER_ID/status \
  -H "Content-Type: application/json" -d '{"status": "CANCELLED", "refunded": true}'
```

**Expected**: `422` — the order is already CANCELLED (terminal), consistent
with the existing terminal-state rule.

## Automated validation

The equivalent of scenarios 1–4 should exist as `TestClient`-based tests in
`app/tests/test_order_router.py`, per constitution Principle III (test-first,
full-branch coverage). Run:

```bash
pytest app/tests/ --cov=app --cov-branch
```

**Expected**: 100% branch coverage on the modified `update_status` function.
