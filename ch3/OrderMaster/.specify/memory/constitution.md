<!--
Sync Impact Report
Version change: [TEMPLATE] → 1.0.0 (initial ratification)
Modified principles: n/a (first concrete version; all five principles newly defined)
Added sections:
  - Core Principles I–V
  - Technology & Persistence Constraints
  - Development Workflow & Quality Gates
  - Governance
Removed sections: none
Templates requiring updates:
  - .specify/templates/plan-template.md ✅ no change needed (Constitution Check gate is generic, reads this file at runtime)
  - .specify/templates/spec-template.md ✅ no change needed (no principle-specific references)
  - .specify/templates/tasks-template.md ✅ no change needed (no principle-specific references)
  - .claude/skills/speckit-*/SKILL.md ✅ no CLAUDE-only or outdated references found
Follow-up TODOs:
  - RATIFICATION_DATE set to the date of this ratification (2026-07-16) since no earlier
    formal ratification exists in repo history; treat as authoritative going forward.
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
close the gap. **Rationale**: With no database and no auth layer, the test
suite is the only safety net protecting the state machine's correctness —
partial coverage defeats that purpose.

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

## Technology & Persistence Constraints

Runtime is Python with FastAPI, served via `uvicorn app.main:app`. Dependencies
are installed from `requirements.txt`. Order state lives in a process-local
in-memory dictionary (`app/store.py`); there is no external datastore, cache,
or message broker in this project, and none should be added without the
explicit-decision process described in Principle II.

## Development Workflow & Quality Gates

Every change touching order transitions MUST route through `update_status` in
`app/order_router.py` (Principle I) and MUST NOT alter the 422 status code on
invalid transitions (Principle IV) without explicit flagging. New or changed
behavior MUST include FastAPI `TestClient` tests under `app/tests/` covering
both the happy path and the failure mode, and the suite MUST retain 100%
branch coverage before a change is considered complete (Principle III). Code
review for this project MUST check proposed changes against the "what this
codebase deliberately doesn't have" list (Principle II, Principle V) and
reject or flag any addition to it that wasn't explicitly requested.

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

All feature plans and code reviews MUST verify compliance with the Core
Principles above; unresolved violations must be justified in the plan's
Complexity Tracking section or the change must be redesigned to comply.

**Version**: 1.0.0 | **Ratified**: 2026-07-16 | **Last Amended**: 2026-07-16
