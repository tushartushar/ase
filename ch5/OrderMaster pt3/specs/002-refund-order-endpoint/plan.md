# Implementation Plan: Refund Order Endpoint

**Branch**: `002-refund-order-endpoint` | **Date**: 2026-07-25 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-refund-order-endpoint/spec.md`

## Summary

Add a dedicated `POST /orders/{id}/refund` endpoint matching
`api/refund.openapi.yaml`'s external contract exactly (path, required
`Idempotency-Key` header, 200/422 response shapes). Internally it is a thin
wrapper: it first checks whether the order already carries a refund whose
stored idempotency key matches the incoming one (returning that stored
result directly if so), and otherwise delegates the actual cancellation +
refund-recording to the existing `update_status` in `app/order_router.py` —
the same function `001-cancel-with-refund` already extended. No new mutation
path for `order.status` is introduced.

## Technical Context

**Language/Version**: Python 3.11+ (matches existing codebase)

**Primary Dependencies**: FastAPI (>=0.111.0), Pydantic (via FastAPI) —
`uuid.uuid4` (stdlib, already used for order IDs) generates refund IDs.
**New**: Schemathesis (test-only dependency, per constitution Principle VII
amendment) — installed the same ad hoc way `pytest`/`pytest-cov` already are
in this project (not tracked in `requirements.txt`, which currently carries
only runtime dependencies).

**Storage**: In-memory `dict[str, Order]` in `app/store.py` (existing) — the
idempotency key and refund ID are added as fields on the existing embedded
`Refund` model, not a new store

**Testing**: Two-tier, per constitution Principle VII (added 2026-07-25,
v1.2.0) — contract conformance for `POST /orders/{id}/refund` MUST be proven
by **Schemathesis**, run against `api/refund.openapi.yaml`, not by
hand-written request/response assertions. The existing hand-written
`TestClient` tests in `app/tests/test_order_router.py` (from the original
`/speckit-tasks` pass) are reclassified as coverage of internal business
logic (idempotency replay correctness, refund amount correctness) — still
valid and still required by Principle III, but no longer counted as contract
proof for this endpoint specifically.

**Target Platform**: Linux/macOS server process (uvicorn), single-process —
unchanged

**Project Type**: Single web-service project (existing `app/` package)

**Performance Goals**: N/A — no targets stated or implied

**Constraints**: Must not add a database, auth, background jobs, external
integrations, or persistence abstraction (Principles II & V); must not
change the 422 status code contract (Principle IV); all `order.status`
mutations must continue to route through `update_status` (Principle I);
the endpoint's external HTTP surface (path, headers, response shapes) MUST
match `api/refund.openapi.yaml` exactly (Principle VI); contract conformance
for this endpoint MUST be proven via Schemathesis, not hand-written
assertions (Principle VII — see note below)

**Scale/Scope**: One new route, two extended models (`Refund`,
`UpdateStatusRequest`), one new response model (`RefundResponse`) — already
implemented in `001-cancel-with-refund`/`002-refund-order-endpoint`; this
plan amendment's scope is *only* adding the Schemathesis contract-conformance
suite, not changing the endpoint's behavior

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

**Note on constitution state**: Principle VI ("External Contracts Are
Binding") was formally ratified via `/speckit-constitution` as v1.1.0
(2026-07-25). A second amendment, v1.2.0 (2026-07-25), added **Principle
VII** ("Contract-Bound Endpoints Are Tested By Schema, Not By Hand"), which
made this endpoint's existing hand-written test suite retroactively
insufficient as *contract proof* (though still valid as internal-logic
coverage, per Principle VII's carve-out). This plan amendment exists to
close that gap by adding a Schemathesis suite. This Constitution Check is
current as of v1.2.0.

| Principle | Check | Result |
|---|---|---|
| I. State machine is single source of truth | The new endpoint's idempotency short-circuit is a *read-only* check; the only path that mutates `order.status` or creates a `Refund` is `update_status`, extended (not duplicated) to accept an idempotency key. | PASS |
| II. Deliberate simplicity over hardening | No database, auth, queue, or external integration added. Idempotency key is a plain field on the existing embedded `Refund`, not a new subsystem. Schemathesis is a test-only addition, not a runtime dependency. | PASS |
| III. Test-first, full-branch coverage | Plan requires tests for: fresh refund success, matching-key replay (no second mutation), mismatched-key-on-refunded-order rejection, non-refundable-state rejection, missing-order rejection, missing-header rejection. Already implemented; still valid as internal-logic coverage under Principle VII's carve-out. | PASS |
| IV. The 422 contract is immutable | All rejections reuse `update_status`'s existing `HTTPException(422, ...)` and `HTTPException(404, ...)`, propagated unchanged; FastAPI's built-in required-header validation also returns 422. | PASS |
| V. Storage stays thin and in-memory | `refund_id` and `idempotency_key` are added fields on the existing `Refund` Pydantic model, stored in the same `store.py` dict. No repository, adapter, cache, or ORM introduced. | PASS |
| VI. External contracts are binding | `contracts/refund-order.md` (Phase 1) mirrors `api/refund.openapi.yaml` exactly — same path, same required header, same 200/422/404 response shapes. The response model (`RefundResponse`) intentionally exposes only `refund_id`/`amount`/`status`, not the internal `refunded_at` field, so as not to add fields the published contract doesn't declare. **Two schema-authoring defects found and fixed while adding the Schemathesis suite (T019, T022)**: the `id` path parameter was never declared, and the `404` (order not found) response — already correct, existing app behavior per FR-005 — was never documented in the contract file. Both fixed in `api/refund.openapi.yaml` and mirrored in `contracts/refund-order.md`. | PASS |
| VII. Contract-bound endpoints are tested by schema, not by hand | `app/tests/test_refund_contract.py` runs Schemathesis against `api/refund.openapi.yaml` (loaded via `schemathesis.openapi.from_path`, executed in-process against the ASGI app) as this endpoint's contract-conformance proof. Hand-written tests in `test_order_router.py` remain, covering internal business logic only (idempotent replay, refund amount correctness) per this principle's carve-out. | PASS |

No violations. Complexity Tracking is not needed for this feature.

**Cross-cutting risk to flag before implementation**: `UpdateStatusRequest`
(used by the existing public `PATCH /orders/{id}/status` endpoint) gains a
new optional `idempotency_key` field so that `update_status` can stamp it
onto the `Refund` it creates. This is a small, backward-compatible addition
(defaults to `None`, existing callers unaffected), but it does mean the
*existing* status-update endpoint's request schema grows a field that only
really has meaning for the *new* refund endpoint's internal use. This is
intentional (keeps all `Refund` creation inside `update_status`, per
Principle I) but is flagged here rather than introduced silently.

## Project Structure

### Documentation (this feature)

```text
specs/002-refund-order-endpoint/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md         # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
│   └── refund-order.md
└── tasks.md              # Phase 2 output (/speckit-tasks command — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
app/
├── main.py                    # FastAPI app; no changes expected
├── models.py                  # Order, OrderStatus, UpdateStatusRequest, VALID_TRANSITIONS, Refund
│                               #   -> add `refund_id: str` and `idempotency_key: Optional[str] = None`
│                               #      to Refund; add `idempotency_key: Optional[str] = None` to
│                               #      UpdateStatusRequest; add new RefundResponse model
├── store.py                   # In-memory dict — no changes expected
├── order_router.py            # update_status — stamps refund_id/idempotency_key when creating a
│                               #   Refund; new `refund_order` route added here (same router,
│                               #   same file — keeps all order-mutation-adjacent logic together)
├── bulk_cancel.py             # Unaffected by this feature
└── tests/
    ├── test_order_router.py       # Existing hand-written tests — reclassified as internal-logic
    │                               #   coverage (Principle VII carve-out), not contract proof
    └── test_refund_contract.py    # NEW — Schemathesis suite run against api/refund.openapi.yaml;
                                    #   this is what proves Principle VI/VII conformance now

api/
└── refund.openapi.yaml        # Existing — the binding external contract (Principle VI); unchanged
                                #   by this feature, now also the schema Schemathesis fuzzes against
```

**Structure Decision**: Single existing FastAPI project (`app/`). The new
route is added to the existing `order_router.py` (same router, same
`/orders` prefix) rather than a new module, since it is conceptually another
facet of order cancellation and must stay adjacent to `update_status` for
Principle I to remain easy to verify by reading one file. The new
Schemathesis suite lives in its own file, `test_refund_contract.py`, kept
separate from the hand-written `test_order_router.py` so the two are never
confused about which one is proving contract conformance (Principle VII).

## Complexity Tracking

*No entries — Constitution Check reported no violations once this
amendment's Schemathesis suite is implemented (see Principle VII row above).*
