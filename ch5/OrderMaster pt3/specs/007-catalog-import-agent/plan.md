# Implementation Plan: Supplier Catalog Import Agent

**Branch**: `007-catalog-import-agent` | **Date**: 2026-10-24 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/007-catalog-import-agent/spec.md`

## Summary

The feature adds a tenant-scoped product catalog, with drafts, one validation function and publishing, that merchants can use by hand. On top of it sits an import run. An LLM agent reads a supplier's CSV sheet and declares two decisions, a column mapping and a pricing rule, plus per-row overrides, merges and exceptions. The host parses every row, prices every draft and validates the batch. A host-owned exit check decides when the run may go to review. The merchant then publishes the exact batch they reviewed (by batch hash), sends it back or discards it.

A per-tenant ladder of five rungs controls how much the agent does. Two of the rungs, "off" and "saved mapping", run with no model. Every run keeps an append-only trajectory.

Technically, the work is three packages with a one-way dependency: `app/catalog` ← `app/imports` ← `app/import_agent`. The run is a state machine with a single transition function. The agent is a hand-written loop over a `ModelGateway` seam. `AnthropicGateway` is the real implementation, and `ScriptedGateway` drives every test. The Anthropic gateway uses the Messages API with client-side tools, `claude-opus-5-5`, strict tool schemas and an append-only history. Three new OpenAPI contracts are proven by Schemathesis.

## Technical Context

**Language/Version**: Python 3.14 (`.venv`)

**Primary Dependencies**: FastAPI 0.136, pydantic 2.13, `anthropic` (optional extra, already in `requirements-agents.txt`), schemathesis 4.24 (dev). No new dependency. CSV reading uses the standard library (research R8).

**Storage**: Process-local in-memory dicts in `app/catalog/store.py` and `app/imports/store.py` (R5). Everything is lost on restart.

**Testing**: pytest with `TestClient`, 100% branch coverage, and `ScriptedGateway` for every agent path. In-process Schemathesis for the three new contracts, plus `scripts/fuzz_contracts.sh` against a live server (R14).

**Target Platform**: A single uvicorn process (Linux or macOS)

**Project Type**: A web service (an existing single FastAPI project)

**Performance Goals**: A run with no model reaches its stop in under 1 s for a 2,000-row sheet. A model-backed request is bounded by the budgets below, not by throughput.

**Constraints**:
- Each request drives a run synchronously to its next stop, with no background work. Each request has a wall-clock budget of 180 s, and each run a budget of 40 model turns.
- Requests on the same run are serialised: a second concurrent request gets 409 (R7).
- Sheets are at most 1 MB, with 1 to 2,000 rows (R8).
- The agent never writes a price and never receives the tenant as an argument (FR-011, FR-013).

**Scale/Scope**:
- New code: 3 packages, about 20 modules.
- 16 new endpoints across 3 contracts.
- Demo seed: about 60 products and 3 sheets.
- New tests: about 150.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Order state machine | No order code changes. The run lifecycle copies the pattern: one `transition` function, a transition table, and an AST test that no other module writes a run's status (R6) | PASS |
| II. Deliberate simplicity | No database, authentication, queue or background job. The only outside call is the model provider behind a seam, as the refund agent already does, and it is optional. **Surfaced**: two new environment variables, `ORDERMASTER_SEED_DEMO` and `ORDERMASTER_IMPORT_AGENT=scripted-finish`, are used only for demos and live fuzzing (R14) | PASS, surfaced |
| III. Tests and 100% branch coverage | `ScriptedGateway` for every agent path and a fake client for `AnthropicGateway` (R3). Happy and failure tests for every story (quickstart A1 to A13) | PASS |
| IV. 422 on invalid order transitions | Untouched. New endpoints use 409 for refusals that depend on state, and 422 for malformed requests (R13) | PASS |
| V. Thin in-memory storage | Plain dicts and lists in two `store.py` modules, with no repository layer (R5) | PASS |
| VI. Contracts are binding | `api/catalog.openapi.yaml`, `api/import-runs.openapi.yaml` and `api/import-settings.openapi.yaml` are written before the code (see [contracts/](contracts/)). The existing three contracts stay byte-identical (FR-042) | PASS |
| VII. Proof by schema fuzzing | One in-process Schemathesis test per contract with all checks, seeded states and a 2xx-reached collector, plus the live script (R14) | PASS |

**Repository guard**: `.claude/hooks/block_direct_status_writes.py` blocks writes to any `status` attribute outside `app/order_router.py`. The new lifecycle module and the catalog's publish function must write status. R15 proposes adding exactly those two files to the hook's allow-list, in the same change that creates them, and the AST tests then keep every other module out. **Approved by the user on 2026-10-24 (option A).** It is not a constitution violation, because Principle I governs orders only, but the hook is a guard the user put in place.

**Post-design re-check**: All gates still pass. The design added no infrastructure beyond what Technical Context lists. The contracts cover every endpoint in FR-039.

## Project Structure

### Documentation (this feature)

```text
specs/007-catalog-import-agent/
├── spec.md
├── plan.md               # this file
├── research.md           # R1–R15
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── catalog.openapi.yaml
│   ├── import-runs.openapi.yaml
│   └── import-settings.openapi.yaml
├── checklists/requirements.md
└── tasks.md              # /speckit-tasks
```

### Source Code (repository root: `src/OrderMaster`)

```text
app/
├── catalog/                    # US1 — knows nothing about imports
│   ├── __init__.py
│   ├── models.py               # Product, Variant, ProductIn, ValidationProblem
│   ├── validation.py           # validate(product, tenant_id, batch): the one rule set (FR-002)
│   ├── service.py              # create/replace/delete draft, search, publish_product (writes status; R15)
│   ├── router.py               # /products… (api/catalog.openapi.yaml)
│   └── store.py                # products, publish_ledger
├── imports/                    # host side of import runs — never imports app.import_agent
│   ├── __init__.py
│   ├── models.py               # ImportRun, ColumnMapping, PricingRule, Override, Merge, RowException, …
│   ├── lifecycle.py            # RUN_TRANSITIONS, transition() — only writer of run status (R6, R15)
│   ├── sheet.py                # read, limits, profile, rows (R8)
│   ├── template.py             # fixed "off" template (FR-031)
│   ├── mapping.py              # apply ColumnMapping → parsed rows, product types (FR-013a)
│   ├── pricing.py              # PricingRule → price, rounding, MAP (R9)
│   ├── sandbox.py              # rebuild drafts for a run, sandbox summary (FR-014)
│   ├── tools.py                # host implementations of the 12 tools; RunContext
│   ├── exit_check.py           # FR-019/FR-033
│   ├── summary.py              # review summary + batch hash (FR-023/FR-024, R10)
│   ├── publisher.py            # FR-025–FR-027, FR-035 (R11)
│   ├── rungs.py                # off / saved_mapping / act_and_notify host paths (R12)
│   ├── driver.py               # RunAgent protocol; create/answer/send-back/discard orchestration, run locks (R2, R7)
│   ├── seed.py                 # demo tenant, preferences, three sheets, fuzz runs
│   ├── router.py               # /import-runs… (api/import-runs.openapi.yaml)
│   ├── settings_router.py      # /import-settings (api/import-settings.openapi.yaml)
│   └── store.py                # runs, settings, approved_mappings, preferences
├── import_agent/               # imported only by app/main.py
│   ├── __init__.py
│   ├── gateway.py              # ModelGateway, ModelTurn, ScriptedGateway, AnthropicGateway (R3)
│   ├── prompt.py               # PROMPT_VERSION, system prompt
│   ├── dispatch.py             # tool schemas, arg validation, never raises (FR-015, R4)
│   └── import_agent.py         # ImportAgent.advance(): budgets, trajectory, finish handling
├── main.py                     # + routers, app.state.import_agent, optional demo seed
└── tests/
    ├── test_catalog_validation.py, test_catalog_router.py, test_catalog_contract.py
    ├── test_import_sheet.py, test_import_mapping.py, test_import_pricing.py
    ├── test_import_lifecycle.py, test_import_exit_check.py, test_import_summary.py
    ├── test_import_publisher.py, test_import_rungs.py, test_import_router.py
    ├── test_import_settings.py, test_import_runs_contract.py, test_import_settings_contract.py
    ├── test_import_agent_loop.py, test_import_agent_dispatch.py, test_import_agent_gateway.py
    ├── test_import_scenarios.py   # quickstart A1–A9 end to end
    └── test_import_boundaries.py  # FR-041 import rule, R6 single writer
api/
├── catalog.openapi.yaml        # copied from contracts/
├── import-runs.openapi.yaml
└── import-settings.openapi.yaml
.claude/hooks/block_direct_status_writes.py   # allow-list +2 paths (R15, pending approval)
README.md, CLAUDE.md                          # new endpoints, rungs, env vars
```

**Structure Decision**: This is the existing single FastAPI project, with three new packages under `app/` (R1). Tests stay flat in `app/tests/`, as CLAUDE.md requires. Existing order, refund, review and ladder modules are not edited. `app/main.py` is the only existing module that changes: it adds three routers and the composition of the agent.

## Implementation Order

The priorities in the spec give the order, and each step is testable on its own:

1. **Catalog (US1)**: models, validation, service, router, contract and test. This step also adds the hook allow-list (R15).
2. **Host import core**: sheet, mapping, pricing, sandbox, lifecycle, exit check, summary and hash. Each is tested as pure functions.
3. **Agent (US2, US4)**: gateway, dispatch, loop and prompt, then the driver and router for create, get, answers and trajectory.
4. **Review (US3)**: publisher, send-back, discard and partial publish.
5. **Ladder (US5)**: settings router, rungs, approved mappings and the run's notification field.
6. **Recording (US6)**: trajectory completeness and the agent release.
7. **Proof**: the three contract tests, the boundary tests, the live fuzz, the quickstart, and documentation (README, CLAUDE.md).

## Risks

- **Size**: this is the largest feature so far. The order above gives a working catalog after step 1, and a usable no-model import after step 5 even without the agent. Tasks should keep that order.
- **Contract fuzzing on stateful endpoints**: a random `batch_hash` can never match, so `publishImportRun` can reach 200 only through the contract's example. The seeded fuzz run must have a fixed, known hash, and that value goes into the contract as the example at implementation (R14).
- **Real-model behaviour is unverified by tests**: by design, no test calls a live model. Quickstart Part C is the only real-model check, and its result is recorded as an observation, not a pass or fail.

## Complexity Tracking

No constitution violations to justify. The one approval needed (R15, the hook allow-list) is listed under Constitution Check.
