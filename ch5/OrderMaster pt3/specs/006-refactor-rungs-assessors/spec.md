# Feature Specification: Refactor Rungs and Assessors

**Feature Branch**: `006-refactor-rungs-assessors`

**Created**: 2026-10-11

**Status**: Draft

**Input**: User description: "We need to refactor this four rung implementation. The goal is to have a clear understanding of each rung and accessor. Also, it should be easy to add a new rung or accessor without many changes. Suggest a few options."

This is a **refactor**: observable behaviour must not change. ("Accessor" in the request means *assessor*, the component that judges a refund request. This spec uses "assessor" throughout.)

## Clarifications

### Session 2026-10-11

- Q: Which structure? → A: Option A. Each rung is defined by a rung policy object that names its assessor and its behaviour at two fixed decision points: before judging, and after all checks. The refund pipeline stays a single fixed template that calls those decision points.
- Q: How does the review API identify a rung? → A: It keeps the integer position, with no contract change. Internally a rung is identified by its name, independent of its position, so held entries keep their meaning if a rung is inserted.
- Q: Can operators choose a rung's assessor by configuration? → A: No. The pairing is fixed in code; changing a rung's assessor is a one-line, reviewed code change.

## Two Concepts That Are Mixed Today

| | Assessor | Rung |
|---|---|---|
| Question it answers | What is the refund ground for this request? | Who has authority, and does the system act on the answer? |
| Produces | A judgment: ground, reasoning, evidence. Never an action | A disposition: execute, hold with a recommendation, or hold before judging |
| Trust | Untrusted; it may read customer text through a model | Operator policy |
| Today | Rules, agent (model), none | Agent (4), recommend (3), rules (2), kill switch (1) |

Each rung combines an assessor with a disposition:

| Rung | Assessor | Disposition |
|---|---|---|
| Agent | agent | execute |
| Recommend | agent (the same one) | hold as `recommendation` after all checks |
| Rules | rules | execute |
| Kill switch | none | hold as `kill_switch` before judging |

## Current State: Where a Rung Is Defined Today

Measured on branch `004-refund-allocation-ladder`, with feature 004 complete but uncommitted. A single rung's definition is spread over the following places:

| Concern | Location |
|---|---|
| Rung identity, order and number | Rung enumeration in the ladder module |
| Rung name and configuration value | Two lookup tables in the ladder module |
| Which assessor the rung uses | A conditional in the refund policy module, which reads the active rung a second time |
| What the rung does before judging (kill switch) | A conditional in the refund pipeline |
| What the rung does after all checks (recommend) | A second conditional in the refund pipeline |
| Hold triggers the rung creates, and whether they can be approved | Trigger lists in two model modules, plus a reject-only list in the pipeline |
| Public names and triggers | Three published contracts |

Adding a rung today means editing the shared refund pipeline. To understand one rung, a reader has to visit at least four places.

## Options

The options differ in how much they centralise, and in how far they protect the pipeline's ordering guarantee: every check that can hold a request runs before the single write.

| Option | What a rung becomes | Adding an assessor | Adding a rung | Ordering guarantee | Fit |
|---|---|---|---|---|---|
| **A. Rung policy objects with hooks** (strategy + template) | One small policy per rung: its assessor, plus what it does at two fixed points (before judging, after all checks). The pipeline stays one fixed template | Write the assessor; reference it from a policy | One new policy, plus name, order, triggers and contracts. The pipeline is untouched unless a new decision point is needed | Kept in one template | Recommended. Clear one-place definition per rung; small change |
| **B. Declarative rung table** | One row per rung: name, order, assessor name, disposition (`execute`, `hold_after_checks`, `hold_before_judging`), and trigger. The pipeline reads the row | Register the assessor by name; reference the name in a row | One table row, *if* an existing disposition fits; otherwise a new disposition in the pipeline | Kept in one template | Simplest to read: all four rungs side by side in one table. Least flexible for new kinds of behaviour |
| **C. Composable stage pipeline** (chain of stages) | Each rung is an ordered list of stages (screen, extract, retrieve, assess, validate, recommend-or-execute) | Write an assessor stage | Assemble a new stage list | **At risk**: each rung owns its own order, so "holds before the write" must be re-proved per rung | Most flexible; heavier; contradicts the single-place guarantee unless extra checks are added |
| **D. Minimal: assessor registry only** | Rung branches stay where they are; only the rung-to-assessor choice moves into one table, and assessors are registered by name | Register the assessor; one table entry | Still requires editing the pipeline | Unchanged | Smallest change; does not meet the "easy to add a rung" goal |

Options A and B can be combined: a declarative table whose rows point at policy objects for any non-standard behaviour.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Understand a rung in one place (Priority: P1)

A developer or book reader wants to know exactly what the recommend rung does. They open one definition and see its assessor, what it does before judging, what it does after all checks, the trigger it creates, and its place in the ladder. They do not need to read the refund pipeline.

**Why this priority**: This is the stated goal ("a clear understanding of each rung and accessor"). It also makes the rest reviewable.

**Independent Test**: For each of the four rungs, a reviewer reads only that rung's definition and correctly states its assessor, its disposition and its trigger. Answers are checked against the behaviour the existing tests prove.

**Acceptance Scenarios**:

1. **Given** the refactored code, **When** a reader looks up any rung, **Then** its assessor, disposition, trigger, name and position are found in one definition.
2. **Given** the refactored code, **When** a reader looks up any assessor, **Then** it is defined once and makes no reference to rungs.
3. **Given** the refactored code, **When** the refund pipeline is read, **Then** it contains no branch on a specific rung.

---

### User Story 2 - Add an assessor without touching rung or pipeline logic (Priority: P2)

A developer adds a new assessor (for example, a different model, or a rules-and-model hybrid) and places it on an existing rung.

**Why this priority**: Assessors are expected to change most often.

**Independent Test**: In a test, add a throwaway assessor and attach it to an existing rung. Confirm it is used and that every existing guardrail still applies to its output.

**Acceptance Scenarios**:

1. **Given** a new assessor, **When** it is attached to a rung, **Then** no change is needed to the refund pipeline, the ladder, any other rung or any contract.
2. **Given** a new assessor that returns an unusable judgment, **When** a request is processed, **Then** it is held exactly as today's assessors' unusable judgments are.

---

### User Story 3 - Add a rung with a small, predictable change (Priority: P3)

A developer adds a new rung whose behaviour fits the existing decision points: for example, "shadow", where the rules pay and the agent's opinion is recorded.

**Why this priority**: Rungs change less often than assessors, and a new rung is necessarily visible to operators and callers.

**Independent Test**: In a test, add a throwaway rung using an existing decision point. Confirm that the refund pipeline needed no edit, and that the override, report, configuration and hold-and-review behaviours all work for it.

**Acceptance Scenarios**:

1. **Given** a new rung that fits the existing decision points, **When** it is added, **Then** the refund pipeline is not edited.
2. **Given** a new rung inserted between two existing rungs, **When** it is added, **Then** existing rungs keep their identity, held entries created earlier keep their meaning, and the override still refuses every upward move.
3. **Given** a new rung, **When** it is added, **Then** the only other required changes are its public name in the published contracts (and, only for a new trigger, the trigger lists), its documentation, and its tests. The number of places edited is stated and tested (SC-003).

---

### Edge Cases

- A rung that needs a new decision point, for example changing the customer reply. This is allowed, but it is a deliberate edit to the single pipeline, never a per-rung copy of the pipeline.
- Two rungs sharing one assessor, as recommend and agent do. This must be expressible without duplicating the assessor.
- The rung read once per request (004 research R2). The assessor and the disposition must always come from the same rung, so a concurrent override cannot mix them.
- Reviewer approvals run on every rung (004 FR-012). They are not part of any rung's definition.
- An unknown configured rung still resolves to the kill switch (004 FR-019).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The refactor MUST NOT change observable behaviour: every response, status code, held-entry trigger and field, refund amount and ladder report stays as it is at the start of this feature.
- **FR-002**: Each rung MUST be defined by a rung policy (Option A) that names its assessor (or none) and its behaviour at two fixed decision points: before judging, and after all checks. The refund pipeline MUST be a single fixed template that calls the active rung's policy at those two points.
- **FR-003**: Each rung MUST be defined in one place that states its assessor (or none), its behaviour before judging, its behaviour after all checks, the trigger it holds under, its name, and its position in the ladder.
- **FR-004**: Each assessor MUST be defined once, MUST return a judgment only, and MUST NOT depend on which rung is active.
- **FR-005**: The refund pipeline MUST contain no branch on a specific rung, and MUST keep every check that can hold a request before the single write.
- **FR-006**: For one request, the assessor and the rung behaviour MUST come from a single read of the active rung.
- **FR-007**: Adding an assessor and attaching it to an existing rung MUST NOT require changes to the pipeline, the ladder, other rungs or any contract.
- **FR-008**: Adding a rung that fits the existing decision points MUST NOT require changes to the pipeline or to any request validation. The set of valid rung names MUST come from the ladder itself. A rung that introduces a new hold trigger additionally requires adding that trigger to the trigger lists and the published contracts.
- **FR-009**: A rung's identity MUST be independent of its position, so that inserting a rung does not change the identity of existing rungs or the meaning of held entries. Held entries MUST record the rung by name. The review API MUST keep returning `rung` as an integer, derived from the rung's current position in the ladder, so no contract changes.
- **FR-010**: The pairing of each rung with its assessor MUST be fixed in code. No configuration setting selects an assessor; the existing setting selects only the rung.
- **FR-011**: Reviewer approval and rejection MUST stay outside rung definitions and work the same on every rung.

### Key Entities

- **Assessor**: A named source of judgments. Returns a ground, reasoning and evidence for one request; never acts.
- **Rung**: A named level of authority with a position in the ladder. It pairs an assessor (or none) with a disposition and a hold trigger.
- **Disposition**: What happens once a rung's checks pass: execute, hold after all checks with a recommendation, or hold before judging.
- **Ladder**: The ordered list of rungs. Its order alone defines "up" and "down" for the override.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every existing test passes without changing its assertions. The 330 tests at the start of this feature, branch coverage at 100%, and the three contract fuzz proofs pass. Only test set-up that patches the old assessor-selection point may change (6 places today).
- **SC-002**: No published contract changes. The three contract files are byte-identical before and after.
- **SC-003**: Adding an assessor in production code touches at most 2 code locations: the assessor function and one line in a policy's `assessor()`. The test shows the equivalent by substituting a policy. Adding a throwaway rung that fits the existing decision points touches 0 lines of the refund pipeline. Both are demonstrated by tests that are part of this feature.
- **SC-004**: For each of the four rungs, its complete definition fits in one place of at most 25 lines, excluding comments.
- **SC-005**: The refund pipeline contains 0 references to specific rungs.

## Assumptions

- **This builds on feature 004, which must be committed first.** The baseline is the 004 branch with 330 tests, which is currently uncommitted.
- **The review API's integer can shift (accepted, user decision 2026-10-11).** If a rung is later inserted between two others, the API reports the existing rungs' new positions; their stored names are unaffected. A real insertion would therefore also need a review-contract note, and a rung name could be added to the API then.
- **Contracts stay as they are** (FR-001, SC-002). A real new rung would still need contract updates (rung name, triggers). That is inherent to a public rung, not a limitation of the refactor.
- **No new infrastructure** (Principle II). The refactor adds structure, not services, storage or dependencies.
- **Principle I is unaffected**: refunds are still written only through the single state-machine transition point.
- **The demonstration rung and assessor (SC-003) exist only in tests.** They are not shipped.
