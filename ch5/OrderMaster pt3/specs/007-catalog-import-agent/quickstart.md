# Quickstart: Supplier Catalog Import Agent

**Feature**: [spec.md](spec.md) | **Contracts**: [contracts/](contracts/) | **Data model**: [data-model.md](data-model.md)

This guide checks the feature end to end. Part A runs the automated proof, Part B exercises the catalog and the no-model rungs on a live server, and Part C is an optional check against the real model. No step needs a model credential except Part C.

## Prerequisites

```bash
cd src/OrderMaster
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt pytest pytest-cov
```

## Part A. Automated proof

```bash
.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing
PATH=.venv/bin:$PATH ORDERMASTER_SEED_DEMO=1 ORDERMASTER_IMPORT_AGENT=scripted-finish ./scripts/fuzz_contracts.sh
```

**Expected**:
- Every test passes, with branch coverage at 100% (SC-009).
- No test reaches the network. `AnthropicGateway` is tested with a fake client.
- The fuzz script reports no failures for all six contracts: `catalog`, `import-runs` and `import-settings`, plus the three existing ones, which must stay byte-identical (FR-042).

These tests must exist and pass. Each one is named in the feature description or tied to a success criterion.

| # | Scenario | Expected | Source |
|---|---|---|---|
| A1 | Scripted run on the messiest seed sheet: MAP mapped as compare-at, a jacket rule of 2.2× ending .99, `respect_map` off | READY_FOR_REVIEW. Some prices are below MAP, with MAP shown as compare-at. Every price equals the rule price. The exit check passes | SC-002, US2-1 |
| A2 | `finish` while 3 rows are unaccounted | `unaccounted_rows` names those 3 rows, and the run stays WORKING | US2-6, FR-020 |
| A3 | A tool call with `"tenant_id": "other"` in its arguments | The agent receives an error result, the trajectory records the rejected call, and the run continues | SC-004, FR-011 |
| A4 | Publish with a stale `batch_hash` | 409; nothing becomes ACTIVE | SC-005, FR-025 |
| A5 | Send back from READY_FOR_REVIEW | The run returns to WORKING, the agent sees the comment, and the run goes on to its next stop | US3-5, FR-028 |
| A6 | The same product content created by hand and by import | Identical validation problems for every FR-002 rule | SC-008 |
| A7 | "Saved mapping" rung, every row readable, `ScriptedGateway([])` | READY_FOR_REVIEW with zero model calls | SC-006, US5-2 |
| A8 | A glove row priced per pack of 12 | Unit cost is pack cost ÷ 12, priced with the `gloves` entry | US2-2 |
| A9 | Two runs draft the same SKU; both publish | The second ends PARTIALLY_PUBLISHED, listing the refused draft | US3-3, R11 |
| A10 | A host module importing `app.import_agent` | The boundary test fails (checked by a mutation, then reverted) | FR-041 |
| A11 | A run's status written outside `lifecycle.py` | The AST test fails (checked by a mutation, then reverted) | R6 |
| A12 | Turn budget exceeded; wall-clock budget exceeded (fake clock) | FAILED with `turn_budget` or `time_budget`; drafts kept | FR-017, R7 |
| A13 | Two concurrent requests on one run | One proceeds and the other gets 409 "run is busy" | R7 |

## Part B. Live server, no model

```bash
ORDERMASTER_SEED_DEMO=1 .venv/bin/uvicorn app.main:app --port 8000
```

`ORDERMASTER_SEED_DEMO=1` seeds the `demo` tenant: about 60 ACTIVE products, merchant preferences, and the three supplier sheets, exposed to tests as `app/imports/seed.py` constants. Use `H='X-Tenant-Id: demo'` below.

**B1. Catalog by hand (US1).**

```bash
curl -s -X POST localhost:8000/products -H "$H" -H 'Content-Type: application/json' -d '{
  "supplier": "Test", "title": "Rain Shell", "product_type": "jacket",
  "variants": [{"sku": "RS-1", "cost": 40, "price": 39.99}]}' | jq '{id, status}'
curl -s -X POST localhost:8000/products/<id>/validate -H "$H" | jq
curl -s -X POST localhost:8000/products/<id>/publish -H "$H" -i | head -1
curl -s "localhost:8000/products?text=Rain" -H "$H" | jq length
```

**Expected**: the product is created as DRAFT. Validation reports `price_not_above_cost` for `RS-1`, and publishing it returns 409. After a `PUT` that sets the price to 89.99, publishing returns 200 with status ACTIVE. The search count rises by exactly one on publishing. The seed already has ACTIVE titles containing "Rain", so expect 3 before and 4 after on a fresh demo seed.

**B2. The "off" rung with the template sheet (US5-4).**

```bash
curl -s -X PUT localhost:8000/import-settings -H "$H" -H 'Content-Type: application/json' -d '{"rung": "off"}' | jq
python3 -c 'import json,app.imports.seed as s; print(json.dumps({"supplier":"Larkspur Outdoor","instruction":"Import","sheet_csv":s.TEMPLATE_SHEET}))' \
  | curl -s -X POST localhost:8000/import-runs -H "$H" -H 'Content-Type: application/json' -d @- | jq '{id, status, agent_release_id, counts: .summary.counts, batch_hash: .summary.batch_hash}'
```

**Expected**: the run is created at READY_FOR_REVIEW, with `agent_release_id` set to null (no model). The counts match the sheet, with discontinued rows counted under `exceptions_by_reason.discontinued`. Sending the messy sheet on this rung instead returns 409 listing `missing` and `unknown` headers, and creates no run.

**B3. Publish, stale hash and repeat (US3-1, US3-2, US3-4).**

```bash
curl -s -X POST localhost:8000/import-runs/<id>/publish -H "$H" -H 'Content-Type: application/json' -d '{"batch_hash":"'$(printf 0%.0s {1..64})'"}' -i | head -1
curl -s -X POST localhost:8000/import-runs/<id>/publish -H "$H" -H 'Content-Type: application/json' -d '{"batch_hash":"<batch_hash>"}' | jq '{status, reviewed_hash, published_hash, went_live: (.publish_outcome.went_live|length)}'
# repeat the second call
```

**Expected**: the all-zero hash gets 409. The real hash gives PUBLISHED, with `reviewed_hash` equal to `published_hash`. The repeat returns the same outcome, and the count of ACTIVE products does not change. The products show `created_by` `import:<id>`.

**B4. Saved mapping is reused (US5-2).** Set the rung to `saved_mapping` and import the same supplier's template sheet again with new SKUs. **Expected**: READY_FOR_REVIEW with `agent_release_id` null.

**B5. Tenant isolation (FR-007, FR-039).** Repeat `GET /import-runs/<id>` and `GET /products/<id>` with `X-Tenant-Id: other`. **Expected**: 404 for both.

**B6. Trajectory (US6).** `GET /import-runs/<id>/trajectory`. **Expected**: `transition` entries for WORKING → READY_FOR_REVIEW → PUBLISHING → PUBLISHED, `mapping_version` and `rule_version` entries, and an `exit_check` with `passed: true`.

## Part C. Optional: the real model

This part needs `pip install -r requirements-agents.txt` and a configured Anthropic credential. It spends real money. It is not part of the test suite, and nothing in Parts A and B depends on it.

```bash
.venv/bin/uvicorn app.main:app --port 8000   # without ORDERMASTER_IMPORT_AGENT; set ORDERMASTER_SEED_DEMO=1
# rung act_with_approval (the default); submit seed.MESSY_SHEET with the Larkspur instruction from the spec
```

**Check, and record in validation.md**: the final status; the turns used; whether MAP was mapped as compare-at; whether every price equals the rule price; and the `agent_release_id`. The model's choices may differ from the scripted run in A1. The exit check is what guarantees the invariants, whatever path the model takes.
