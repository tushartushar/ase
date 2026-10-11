# Quickstart: Validating Consolidated Refund Processing

**Feature**: [spec.md](spec.md) | **Contract**: [contracts/refund-requests.openapi.yaml](contracts/refund-requests.openapi.yaml) | **Data model**: [data-model.md](data-model.md)

This guide checks the finished feature. Commands run from the repository root (`src/OrderMaster`) using the project virtualenv.

## Prerequisites

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
```

Before recording any result, record the commit (`git rev-parse --short HEAD`) and the schemathesis seed printed by each fuzz run. The baseline values are in [research.md](research.md#baseline-measurements).

## 1. Full suite and branch coverage (Principle III)

```bash
.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider
```

Expected: 0 failures, and 100% branch coverage for every file under `app/`. The baseline was 98% (research B1), so a result below 100% fails this check even if no test fails.

## 2. Contract conformance (Principles VI, VII)

```bash
ls api/                      # expect refund-requests.openapi.yaml only; refund.openapi.yaml and resolution.openapi.yaml gone
.venv/bin/python -m pytest -q app/tests/test_refund_requests_contract.py
PATH=.venv/bin:$PATH ./scripts/fuzz_contracts.sh
```

Expected:
- The in-process contract test passes. Its examples and coverage phases reach both 200 and 202 against the seeded order (research R10).
- The live fuzz run passes. A "repeatedly returned 404" warning from the live run is expected, because its store is empty. The in-process test is the one that proves the success shapes.

## 3. Manual walk-through against a running server

```bash
uvicorn app.main:app --port 8000
```

In another shell, create a SHIPPED order for tenant `acme`. Use the PATCH route to move it PENDING → CONFIRMED → SHIPPED.

```bash
ID=$(curl -s -X POST localhost:8000/orders -H 'content-type: application/json' \
  -d '{"customer_name":"Ada","tenant_id":"acme","items":[{"product":"widget","quantity":1,"unit_price":50}]}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
for s in CONFIRMED SHIPPED; do curl -s -o /dev/null -X PATCH localhost:8000/orders/$ID/status -H 'content-type: application/json' -d "{\"status\":\"$s\"}"; done
```

| # | Request | Expected | Spec |
|---|---|---|---|
| 3a | `PATCH /orders/$ID/status` body `{"status":"CANCELLED","refunded":true}` | 422; message names `/orders/{id}/refund-requests`; order still SHIPPED | FR-004 |
| 3b | `POST /orders/$ID/refund-requests`, header `X-Tenant-Id: other` | 404; body identical to an unknown-ID 404 | FR-007 |
| 3c | `POST /orders/$ID/refund-requests`, header `X-Tenant-Id: acme`, `Idempotency-Key: <uuid K1>`, body `{"message":"the item arrived damaged"}` (default mode `rules`) | 200 `status: refunded`, amount 50.0, ground `UNASSESSED`, a reply; order CANCELLED | US1 |
| 3d | Repeat 3c exactly | 200, response identical to 3c field for field | FR-008 |
| 3e | Repeat 3c with a different key, or with no key | 200, response identical to 3c | FR-008 |
| 3f | Restart with `ORDERMASTER_ASSESSOR=off`, recreate a SHIPPED order, then POST with key K2 | 202 `status: held`, trigger `assessment_unusable`; order still SHIPPED, no refund | FR-005, FR-009 |
| 3g | Repeat 3f with key K2 | 202 with the same `review_id` as 3f | FR-008a |
| 3h | Repeat 3f with key K3 | 202 with a new `review_id` | FR-008b |
| 3i | Restart with `ORDERMASTER_ASSESSOR=bogus`, POST on a SHIPPED order | 202 `assessment_unusable` | FR-009 |
| 3j | `POST /orders/$ID/refund` and `POST /orders/$ID/resolution-requests` | 404 from the framework (no route matches either path); no refund | FR-002 |

## 4. Scenarios covered only by automated tests

These need controlled stubs or concurrency, so they are run as tests, not by hand. Each maps to a test the tasks phase must produce.

| Scenario | Spec | What the test controls |
|---|---|---|
| Reply blocked by the output guardrail: 202 `output_guardrail`, order unchanged, `refund is None`, entry payload holds the decision and the blocked reply | Finding 9, FR-002a, SC-008 | Stub reply composer |
| NO_GROUND assessment held, not executed at 0% | Finding 3, FR-005 | Stub assessor |
| Message-less request for a tenant with a policy corpus: not held as `low_confidence_retrieval` | FR-003 | Seeded policy chunk |
| `agent` mode with no message: held, with no model call | Research R8 | `_FakeClient` that fails if called |
| Two concurrent refund requests for one order: exactly one `Refund`, both callers receive the same `refund_id` | Edge cases, SC-004 | Thread pool and an assessor that waits on a barrier |
| Same pricing change visible on every refund | SC-006 | Monkeypatched `GROUND_VALUE` |
| PENDING, DELIVERED, CANCELLED-without-refund, and a SHIPPED order with total 0.005: 422 with no call to the assessor | US1 scenario 5, spec Clarifications (zero total) | Assessor that fails if called |
