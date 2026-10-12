# Implementation Plan: Resolution Agent data-layer controls

**Branch**: `003-resolution-agent` | **Date**: 2026-08-21 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/003-resolution-agent/spec.md`

## Summary

Add a new Resolution Agent request path that turns a customer's free-text refund/cancellation message into a fixed, hardcoded pipeline — screen input → extract structured claim → retrieve tenant-scoped policy and history → decide (via the existing refund-assessment seam) → validate the decision object → authorize at the tool boundary → act (via the existing `update_status`) → screen the reply — so that untrusted text, cross-tenant data, and refund execution never share a request cycle, and three independent guardrails plus a resource-level authorization check hold even if the plan or the underlying model is wrong. Per the spec's Clarifications, this is built as the minimum new in-memory infrastructure needed to make each acceptance criterion testable (no real vector index, no external policy engine, no hosted CI pipeline), explicitly flagged as an addition to a codebase whose constitution otherwise forbids this class of hardening by default.

## Technical Context

**Language/Version**: Python 3.14 (existing project interpreter; see `.venv`)

**Primary Dependencies**: FastAPI, Pydantic (existing); `anthropic` SDK (existing, optional — already isolated behind `pytest.importorskip` for the extraction/decide steps' LLM-backed strategy). No new third-party dependency is introduced.

**Storage**: In-memory, process-local Python dicts/lists in new modules under `app/resolution/`, following the existing `app/store.py` pattern. No database, cache, or message broker (Principle V, Principle II).

**Testing**: pytest + FastAPI `TestClient`, under `app/tests/`, matching existing convention (Principle III). The retrieval-quality "deploy gate" is itself a pytest test (no CI workflow exists in this repo to hook into).

**Target Platform**: Same single-process `uvicorn app.main:app` server.

**Project Type**: Single backend service (existing FastAPI app) — no new project/frontend.

**Performance Goals**: None specified by the spec; inherits the existing app's implicit demo scale (no explicit throughput/latency target).

**Constraints**: No external datastore/cache/broker/policy-engine SaaS/vector-DB service (Principle II, Principle V — Q1 clarification). No new authentication mechanism — tenant identity is a trusted, caller-supplied header (Q2 clarification). No binary image handling (Q3 clarification).

**Scale/Scope**: Demo scale — a handful of tenants, each with a handful of orders and a handful of policy chunks, matching the existing single-process in-memory store's implicit scale.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. State Machine Is the Single Source of Truth | The plan's "act" step calls `update_status` in-process (same pattern `refund_order` already uses), never mutates `store.orders` directly. No new transition path is introduced. | PASS |
| II. Deliberate Simplicity Over Hardening | This feature adds new state (tenancy, guardrails, authorization, retrieval, eval gate) that the "nothing in this list" bullet points forbid by default. **Explicitly surfaced**: spec Clarifications Q1 records the decision to build the minimum in-memory version of each, not a production system; this plan carries that sizing through every design decision (see research.md). Treated as a flagged exception, not a quiet refactor. | PASS (flagged exception, not silent) |
| III. Test-First, Full-Branch Coverage | Every new module gets a happy-path + failure-mode test under `app/tests/`; `tenant_id` defaults preserve 100% coverage on existing tests (see research.md decision on default tenant). | PASS (enforced in tasks phase) |
| IV. The 422 Contract Is Immutable | Unchanged — the new endpoint's own validation errors use 422 for malformed input, matching FastAPI's standard shape; `update_status`'s existing 422 behavior on invalid transitions is untouched since it's called, not reimplemented. | PASS |
| V. Storage Stays Thin and In-Memory | All new stores (`policy_chunks`, `hold_and_review`, retrieval eval set) are plain in-memory dicts/lists in `app/resolution/store.py`, no repository/ORM abstraction. `tenant_id` on `Order` is a plain field, not a new persistence layer. | PASS |
| VI. External Contracts Are Binding | New customer-facing endpoint `POST /orders/{id}/resolution-requests` gets a published contract, `api/resolution.openapi.yaml`, in this same change, matching the existing `api/refund.openapi.yaml` convention. | PASS (contract authored in Phase 1) |
| VII. Contract-Bound Endpoints Are Tested By Schema, Not By Hand | No schema-fuzzing tool is yet a project dependency (a gap the constitution already records for `/orders/{id}/refund`). `/speckit-analyze` flagged deferring this as CRITICAL (an unresolved MUST needs remediation work, not a deferral note) — resolved by adding tasks.md T030: select a schema-fuzzing tool and prove conformance for both `api/refund.openapi.yaml` and `api/resolution.openapi.yaml`. | PASS — resolved via T030, in scope for this feature |

## Project Structure

### Documentation (this feature)

```text
specs/003-resolution-agent/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── data-model.md         # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
│   └── resolution.openapi.yaml
└── tasks.md             # Phase 2 output (/speckit-tasks command - NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
app/
├── main.py                        # existing — mount new resolution_router
├── models.py                      # existing — extend Order/CreateOrderRequest with tenant_id
├── store.py                       # existing — unchanged (orders dict reused as-is)
├── order_router.py                # existing — unchanged (update_status reused, not modified)
├── refund_policy.py               # existing — unchanged (get_assessor, verify, compute_amount reused)
├── refund_assessors.py            # existing — unchanged (rule_based_assessor/agent_assessor/stub reused)
├── refund_seam.py                 # existing — unchanged (RefundAssessor Protocol reused as-is)
├── resolution_router.py           # NEW — POST /orders/{id}/resolution-requests
└── resolution/                    # NEW package
    ├── __init__.py
    ├── models.py                  # StructuredClaim, DecisionObject, PolicyChunk, HoldAndReviewEntry
    ├── store.py                   # policy_chunks, hold_and_review — in-memory, mirrors app/store.py
    ├── extraction.py              # rule_based_extractor / agent_extractor / stub_extractor (seam, mirrors refund_assessors.py)
    ├── planner.py                 # build_plan() — fixed 4-step pipeline, hardcoded, not model-driven
    ├── tenancy.py                 # tenant-header extraction + tenant-scoped Order/history/policy lookups
    ├── retrieval.py               # ingest_policy_chunk(), retrieve_policy() — tenant filter + fail-closed provenance check
    ├── guardrails.py              # screen_input(), screen_output(), validate_decision() (reuses refund_policy.verify/Rejection)
    ├── authorization.py           # authorize_refund() (tenant ownership) + validate_refund_amount() (bounds check) — both independent of upstream reasoning
    ├── escalation.py              # escalate() — single hold-and-review entry point
    ├── reply.py                   # template-based reply composer (non-LLM by default)
    ├── service.py                 # resolve() — orchestrates the fixed pipeline end to end
    └── eval_retrieval.py          # held-out (query, expected-chunk) pairs per tenant + run_eval()

app/tests/
├── test_resolution_planner.py     # NEW — injection cannot add/reorder plan steps; raw text absent downstream
├── test_resolution_tenancy.py     # NEW — tenant-scoped retrieval structurally excludes other tenants
├── test_resolution_guardrails.py  # NEW — all 3 guardrails, proven independent of a "safe-looking" model stub
├── test_resolution_authorization.py # NEW — tool-boundary rejects wrong-tenant / over-total even if reasoning is wrong
├── test_resolution_retrieval.py   # NEW — fail-closed on missing provenance
├── test_resolution_eval_gate.py   # NEW — retrieval eval set; regression fails this test (the "deploy gate")
└── test_resolution_endpoint.py    # NEW — end-to-end through POST /orders/{id}/resolution-requests

api/
└── resolution.openapi.yaml        # NEW — contract for the new endpoint (Principle VI)
```

**Structure Decision**: Single project, extending the existing flat `app/` package (no frontend/mobile split — this is a backend-only feature). All new Resolution Agent logic lives under a new `app/resolution/` sub-package so it's additive and reviewable as a unit, while every point where it touches order state goes through existing, unmodified modules (`order_router.update_status`, `refund_policy.get_assessor`/`verify`, `refund_assessors.*`, `refund_seam.RefundAssessor`) — satisfying Principle I and the spec's own requirement that the existing refund-assessment seam stay unchanged.

## Complexity Tracking

> Constitution Check passed with one item explicitly flagged rather than silently absorbed — a sizing/scope decision, not an unjustified violation. (A second item, the Principle VII schema-fuzzing gap, was initially deferred here but `/speckit-analyze` flagged that as CRITICAL; it's now resolved as tasks.md T030 instead of tracked as an accepted gap.)

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| New in-memory state: tenancy (`tenant_id` on `Order`), policy chunks, hold-and-review queue, retrieval eval set — all things Principle II's "what this codebase deliberately doesn't have" list would otherwise forbid by default | The spec's acceptance criteria are untestable without *some* representation of tenants, policy documents, and an escalation destination — the concepts don't exist anywhere in OrderMaster today (confirmed by grep: zero `tenant`/`merchant` hits) | Building nothing was considered and rejected during `/speckit-clarify` (Q1): the feature cannot be implemented at all without new state. The mitigation applied is *sizing*, not omission — every new store stays a plain in-memory dict (Principle V), not a real datastore, and the whole feature is called out explicitly here rather than folded quietly into an unrelated change |
