<!--
Sync Impact Report
Version change: 1.1.0 → 1.2.0
Modified principles: III. Test-First, Full-Branch Coverage — narrowed to note it does not
  govern contract-conformance proof for Principle VI endpoints (that's now Principle VII's job)
Added sections:
  - Core Principle VII: Contract-Bound Endpoints Are Tested By Schema, Not By Hand
Removed sections: none
Templates requiring updates:
  - .specify/templates/plan-template.md ✅ no change needed (Constitution Check gate is generic, reads this file at runtime)
  - .specify/templates/spec-template.md ✅ no change needed (no principle-specific references)
  - .specify/templates/tasks-template.md ✅ no change needed (no principle-specific references)
  - .claude/skills/speckit-*/SKILL.md ✅ no CLAUDE-only or outdated references found
  - CLAUDE.md ✅ updated — added a note under "External contracts" pointing to Principle VII
Follow-up TODOs:
  - COMPLIANCE GAP (not a placeholder, a real consequence of this amendment): the
    002-refund-order-endpoint feature's POST /orders/{id}/refund is a Principle VI
    contract-bound endpoint whose only current verification is hand-written TestClient
    assertions (app/tests/test_order_router.py), authored by the same agent that implemented
    it — exactly what Principle VII now forbids as the proof of contract conformance. This
    was compliant when written (Principle VII did not exist yet) but is retroactively
    non-compliant as of this amendment. No schema-fuzzing tool is yet a project dependency.
    Recommend a follow-up task: select and add a schema-fuzzing tool (e.g., Schemathesis)
    against api/refund.openapi.yaml, and treat the existing hand-written refund-endpoint
    tests as supplementary coverage of internal delegation logic, not contract proof.
-->

# OrderMaster Constitution

## Core Principles

### I. The State Machine Is the Single Source of Truth
Order lifecycle transitions (`PENDING → CONFIRMED → SHIPPED → DELIVERED`, or
cancellation from any non-terminal state) MUST happen exclusively through
`update_status` in `app/order_router.py`. No other code path — new endpoint,
background task, or direct mutation of `store.orders` — may change an order's
`status` field. `DELIVERED` and `CANCELLED` MUST remain terminal: no code may
add a transition out of either state without a constitution amendment.
**Rationale**: A single enforcement point is what makes the state machine's
guarantees verifiable. Scattering transition logic across multiple call sites
would let invalid transitions slip through untested paths.

### II. Deliberate Simplicity Over Hardening
This codebase intentionally has no database, no authentication or
authorization, no background jobs or queues, no external integrations
(payment, inventory, email), and no persistence abstraction layer. Suggestions
to add any of these are a real architectural decision, not a routine
improvement, and MUST be surfaced explicitly to the user before being
implemented — never introduced as a quiet refactor alongside unrelated work.
**Rationale**: OrderMaster exists as a minimal, legible demonstration of a
state-machine-driven service. Unrequested hardening adds review burden and
obscures the state machine that is the point of the project.

### III. Test-First, Full-Branch Coverage
New behavior MUST ship with at least one test covering the happy path and one
covering the failure mode, written with FastAPI's `TestClient` and located
under `app/tests/`. The test suite MUST maintain 100% branch coverage;
a change that lowers branch coverage is not complete until additional tests
close the gap. This requirement governs application logic generally; it does
NOT govern proving that a Principle VI contract-bound endpoint's external
behavior matches its published contract — that proof is Principle VII's
responsibility, not hand-written `TestClient` assertions.
**Rationale**: With no database and no auth layer, the test suite is the
only safety net protecting the state machine's correctness — partial
coverage defeats that purpose.

### IV. The 422 Contract Is Immutable
An invalid state transition MUST return HTTP 422 using FastAPI's standard
validation error shape. This status code is part of the public API contract.
Any change to it — including switching to 400, 409, or a custom error body —
is a breaking change and MUST be flagged explicitly to the user rather than
applied silently. **Rationale**: Consumers of this API rely on 422 to detect
"transition not allowed" as distinct from "not found" (404) or malformed input.
Silently renumbering it breaks every existing caller without warning.

### V. Storage Stays Thin and In-Memory
Order data lives only in the in-memory dict in `app/store.py` (referred to as
the thin persistence layer) and vanishes on restart; this is by design, not an
oversight. `store.py` MUST NOT grow abstractions (repository interfaces,
adapters, ORMs) in anticipation of a future real database. If persistence
durability is genuinely needed, that need MUST be raised as an explicit
decision before any code changes. **Rationale**: A thin, obvious storage
module keeps the state machine's behavior easy to trace end-to-end in a single
reading pass.

### VI. External Contracts Are Binding
Any endpoint exposed to a party outside OrderMaster is governed by its
published OpenAPI contract (e.g., files under `api/*.openapi.yaml`). The
contract is the source of truth for that endpoint's path, parameters, and
response shapes; code that diverges from it, in either direction, is a
defect, not a feature. Extending such an endpoint's behavior MUST update the
contract file in the same change, not leave it stale.
**Rationale**: Once a contract is published, callers outside this codebase
depend on it. Treating the contract as authoritative — rather than the
implementation — keeps external integrations from silently breaking when the
code changes.

### VII. Contract-Bound Endpoints Are Tested By Schema, Not By Hand
Any endpoint governed by a published OpenAPI contract (Principle VI) MUST be
verified using a schema-fuzzing tool run against that contract, never by
hand-written request/response assertions authored by the same agent that
implemented the endpoint. Hand-written tests MAY still exist for such an
endpoint's surrounding logic (e.g., its delegation to internal functions),
but MUST NOT be treated as the proof that the endpoint conforms to its
contract — only schema-fuzzing output satisfies that proof.
**Rationale**: An agent that both implements an endpoint and hand-writes its
tests can encode the same misunderstanding of the contract into both,
producing tests that pass without proving conformance. Schema-driven fuzzing
checks the implementation against the contract by a mechanism independent of
whatever the implementer assumed.

## Technology & Persistence Constraints

Runtime is Python with FastAPI, served via `uvicorn app.main:app`. Dependencies
are installed from `requirements.txt`. Order state lives in a process-local
in-memory dictionary (`app/store.py`); there is no external datastore, cache,
or message broker in this project, and none should be added without the
explicit-decision process described in Principle II. Endpoints with a
published contract under `api/*.openapi.yaml` are additionally bound by
Principle VI, and verified per Principle VII using a schema-fuzzing tool
(selection of that tool is an implementation decision, not fixed here).

## Development Workflow & Quality Gates

Every change touching order transitions MUST route through `update_status` in
`app/order_router.py` (Principle I) and MUST NOT alter the 422 status code on
invalid transitions (Principle IV) without explicit flagging. New or changed
behavior MUST include FastAPI `TestClient` tests under `app/tests/` covering
both the happy path and the failure mode, and the suite MUST retain 100%
branch coverage before a change is considered complete (Principle III). Code
review for this project MUST check proposed changes against the "what this
codebase deliberately doesn't have" list (Principle II, Principle V) and
reject or flag any addition to it that wasn't explicitly requested. For any
endpoint with a published contract under `api/*.openapi.yaml`, code review
MUST also verify the implementation matches that contract exactly, and that
any intentional behavior change updated the contract file in the same change
(Principle VI); such an endpoint's contract conformance MUST be demonstrated
via a schema-fuzzing tool run, not by hand-written assertions (Principle VII).

## Governance

This constitution supersedes ad hoc practices for OrderMaster. Amendments
require: (1) the change is written out with old → new text, (2) a version
bump per the policy below, (3) the Sync Impact Report at the top of this file
is updated, and (4) any dependent templates or skill files found to reference
a changed principle are updated in the same change. `CLAUDE.md` in the repo
root is the day-to-day operational reference for contributors and automated
agents; it MUST stay consistent with this constitution — if the two conflict,
treat the conflict itself as a defect to resolve, not as license to pick one.

Versioning follows semantic versioning:
- **MAJOR**: Backward-incompatible removal or redefinition of a principle
  (e.g., relaxing the 422 contract, allowing transitions outside
  `update_status`).
- **MINOR**: A new principle or materially expanded guidance is added.
- **PATCH**: Wording clarifications, typo fixes, non-semantic refinements.

Direct edits to this file outside the `/speckit-constitution` amendment
process (no version bump, no Sync Impact Report entry) are themselves a
governance defect once discovered, and MUST be reconciled — via a proper
amendment recording the change — the next time this file is touched.

All feature plans and code reviews MUST verify compliance with the Core
Principles above; unresolved violations must be justified in the plan's
Complexity Tracking section or the change must be redesigned to comply.

**Version**: 1.2.0 | **Ratified**: 2026-07-16 | **Last Amended**: 2026-07-25
