# OrderMaster

A simple backend service implemented in Python using FastAPI, offering order processing functionality. The application models an order's lifecycle as an explicit state machine. Orders are created in PENDING and advance through CONFIRMED → SHIPPED → DELIVERED, or can be cancelled from any non-terminal state. See "What this codebase deliberately doesn't have" before suggesting hardening.

## Commands

- Install: `pip install -r requirements.txt`
- Run: `uvicorn app.main:app --reload`
- Test: `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing`
- Fuzz contracts: `PATH=.venv/bin:$PATH ORDERMASTER_SEED_DEMO=1 ORDERMASTER_IMPORT_AGENT=scripted-finish ./scripts/fuzz_contracts.sh` (the two variables seed the demo tenant and swap in an agent that only calls finish, so import-run success paths are reachable)
- Import rung: per tenant, through `PUT /import-settings` (`off`, `saved_mapping`, `recommend`, `act_with_approval` default, `act_and_notify`). See README "Supplier imports"
- Refund rung: `ORDERMASTER_ASSESSOR` = `agent`, `recommend`, `rules` (default), or `off` (kill switch; any unknown value too). See README "Refund modes" and "Allocation ladder"


## State machine — the central convention

Orders move through:

    PENDING ──► CONFIRMED ──► SHIPPED ──► DELIVERED
       │            │            │
       └────────────┴────────────┴──► CANCELLED

DELIVERED and CANCELLED are terminal: no further transitions allowed.

Invalid transitions return HTTP 422 with FastAPI's standard validation
error shape. This is part of the public API contract; do not change
the status code without flagging it.

## What this codebase deliberately doesn't have

- No database. Orders live in an in-memory dict that vanishes on restart
- No authentication or authorization
- No background jobs or queues
- No external integrations (payment, inventory, email)
- No persistence layer abstraction — `app/store.py` is intentionally thin

If a change would add any of the above, that's a real decision worth
surfacing, not a quiet refactor.


## Testing

When adding tests, use FastAPI's `TestClient` and
keep tests next to the code under `app/tests/`. New behavior should
come with at least one test covering the happy path and one covering
the failure mode. The tests must support 100% branch coverage.

## Don't-touch list

- Transitions in the state machine must happen using `update_status` in `order_router.py`.
- An import run's status changes only through `transition()` in `app/imports/lifecycle.py`, and a
  product becomes ACTIVE only through `publish_product()` in `app/catalog/service.py` (spec 007).
  `.claude/hooks/block_direct_status_writes.py` allows exactly these two files besides
  `order_router.py`; `app/tests/test_import_boundaries.py` fails if any other module writes a status.
- Host modules (`app/catalog/`, `app/imports/`) never import `app/import_agent/`; only `app/main.py`
  wires the agent in (spec 007 FR-041, checked by `test_import_boundaries.py`).
- No test calls a live model: the import agent runs on `ScriptedGateway` in tests.
- The 422 status code on invalid transitions is part of the API
  contract — changing it is a breaking change

## External contracts

Any endpoint with a published OpenAPI contract under `api/*.openapi.yaml`
(e.g. `api/refund-requests.openapi.yaml`, `api/review.openapi.yaml`,
`api/ladder.openapi.yaml`, `api/catalog.openapi.yaml`, `api/import-runs.openapi.yaml`,
`api/import-settings.openapi.yaml`) is governed
by that file — it is the source of truth for that endpoint's path,
parameters, and response shapes. Code that diverges from a published
contract, in either direction, is a defect. If you change such an
endpoint's behavior, update the contract file in the same change.

Such an endpoint's conformance to its contract must be proven with a
schema-fuzzing tool run against that contract — not with hand-written
`TestClient` request/response assertions authored by whoever implemented
the endpoint. Hand-written tests may still cover the endpoint's internal
delegation logic, just not stand in as contract proof.

Contract conformance is proven with [Schemathesis](https://schemathesis.readthedocs.io/)
(`requirements-dev.txt`). Run `./scripts/fuzz_contracts.sh` to fuzz every
`api/*.openapi.yaml` contract against a locally started instance of the app.
Contracts that declare their own OpenAPI `links` (catalog, import-runs) are fuzzed with
link inference off (`scripts/explicit-links.schemathesis.toml`), because Schemathesis
4.24's inference fills `X-Tenant-Id` from a product id.
