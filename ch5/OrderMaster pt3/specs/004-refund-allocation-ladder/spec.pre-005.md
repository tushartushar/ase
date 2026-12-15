# Feature Specification: Refund Allocation Ladder (Recommend and Kill-Switch Rungs)

**Feature Branch**: `004-refund-allocation-ladder`

**Created**: 2026-10-10

**Status**: Draft

**Input**: User description: "We already have fully autonomous agent solution that we designed in the last chapter for OrderMaster. We also have a rule-based refund processor. Let's implement two more rungs in the allocation ladder. One more agent-based solution will follow the same path as our autonomous agent but without the final action part. This rung will come up a recommendation but will leave the final decision to human evaluator. The bottom rung in this ladder is the kill switch, implying all refund requests queue up for manual review."

## Clarifications

### Session 2026-10-10

- Q: Which refund entry points does the ladder govern? → A: All three. These are the customer resolution-request endpoint, the direct refund endpoint, and the cancel-with-refund status change. The published refund contract gains an "under review" response, and the status-change response changes for cancel-with-refund on rungs 1 and 3.
- Q: How is the rung switched? → A: The configured value sets the starting rung. A runtime override can only move the rung down the ladder. Moving up requires changing the configuration and restarting, which clears the override.

## Context: The Allocation Ladder

The allocation ladder is the set of operating modes that decide who holds authority over a refund decision. An operator places the system on exactly one rung at a time. Two rungs exist today and this feature adds two.

| Rung | Name | Who decides the refund | Who executes it | Status |
|------|------|------------------------|-----------------|--------|
| 4 (top) | Autonomous agent | Resolution Agent | Resolution Agent | Exists (feature 003) |
| 3 | Agent recommends, human decides | Human reviewer, informed by an agent recommendation | System, only after reviewer approval | **New** |
| 2 | Rule-based processor | Fixed refund rules | System | Exists |
| 1 (bottom) | Kill switch | Human reviewer, with no machine input | System, only after reviewer approval | **New** |

The existing "assessment off" setting does not behave as a kill switch. When the assessment is empty the system falls back to the rule-based processor and still issues the refund. This feature introduces a true kill switch in which no refund is issued without a human decision.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Operator pulls the kill switch (Priority: P1)

An operator sees something wrong with automated refunds (a misbehaving model, a policy dispute, a fraud wave) and moves the system to the bottom rung. From that moment, every refund request is accepted, recorded in the manual review queue, and answered with "under review". No refund money moves and no order changes state until a human reviewer acts on the queued request.

**Why this priority**: The kill switch is the safety floor for every other rung. Without it, the only way to stop automated refunds is to take the service down. It is also the simplest rung and delivers value alone.

**Independent Test**: Place the system on the kill-switch rung, submit refund requests through the resolution-request endpoint, the direct refund endpoint, and the cancel-with-refund status change, and confirm that each request lands in the review queue, receives an "under review" response, and leaves the order status and refund record unchanged.

**Acceptance Scenarios**:

1. **Given** the system is on the kill-switch rung and a CONFIRMED order exists, **When** a customer submits a refund request for it, **Then** the request is placed in the manual review queue, the response says the request is under review and gives a review reference, and the order stays CONFIRMED with no refund recorded.
2. **Given** the system is on the kill-switch rung, **When** a refund request arrives that the autonomous agent would have approved, **Then** no agent and no refund rule is consulted, and the queued entry carries no recommendation.
3. **Given** a queued kill-switch request, **When** a reviewer approves it, **Then** the order is cancelled with a refund through the normal order state machine and the amount follows the existing refund pricing for the ground the reviewer chose.
4. **Given** a queued kill-switch request, **When** a reviewer rejects it, **Then** the order is unchanged and the queue entry records the rejection, the reviewer's stated reason, and the time.
5. **Given** the system is on the kill-switch rung, **When** a refund request arrives for an order that does not exist or is not visible to the caller, **Then** the existing not-found response is returned and nothing is queued.
6. **Given** the system is on the kill-switch rung and a CONFIRMED order exists, **When** a caller requests cancel-with-refund through the status change or the direct refund endpoint, **Then** the request is queued, the response says "under review" with a review reference, and the order stays CONFIRMED.
7. **Given** the system is on the kill-switch rung, **When** a caller requests a status change that is invalid for the order (for example, cancelling a DELIVERED order), **Then** the existing invalid-transition error is returned and nothing is queued.

---

### User Story 2 - Agent recommends, human decides (Priority: P2)

On rung 3, a refund request travels the same path that rung 4 uses for its entry point, and stops before the action. For the resolution-request endpoint that path is the Resolution Agent pipeline. For the direct refund endpoint and cancel-with-refund it is the agent refund assessment followed by the existing assessment checks. The resolution-request path covers input screening, claim extraction, the committed plan, tenant-scoped policy and history retrieval, the refund decision, decision validation, and the authorization check. The path stops before the action. In place of the refund, the system records the agent's recommendation (refund ground, proposed amount, reasoning, evidence) in the review queue, and a human reviewer makes the final call.

**Why this priority**: This rung keeps most of the agent's value (triage, proposed ground, proposed amount, reasoning) while keeping a human accountable for every refund. Operators can use it to step down from full autonomy without losing the agent's analysis. It depends on the review queue and the reviewer decision flow from Story 1.

**Independent Test**: Place the system on the recommend rung, submit a request that the autonomous agent resolves when on rung 4, and confirm that the response says "under review", the queued entry holds the same ground and amount the autonomous agent would have produced, and no refund has been issued.

**Acceptance Scenarios**:

1. **Given** the system is on the recommend rung and a SHIPPED order exists, **When** a customer submits a refund request that passes every guardrail and check, **Then** the request is queued with a recommendation containing ground, proposed amount, reasoning, and evidence products, the response says the request is under review, and the order stays SHIPPED with no refund recorded.
2. **Given** identical order state, request text, and decision component output, **When** the same request is processed on rung 4 and on rung 3, **Then** the rung 3 recommendation's ground and amount equal the ground and amount rung 4 executed.
3. **Given** the system is on the recommend rung, **When** a request trips any guardrail, the authorization check, or low-confidence retrieval, **Then** it is routed exactly as rung 4 routes it today (same trigger, same single review queue) and no recommendation is attached.
4. **Given** a queued recommendation, **When** the reviewer approves it as recommended, **Then** the refund is issued through the normal order state machine at the recommended amount.
5. **Given** a queued recommendation, **When** the reviewer approves it with a different ground, **Then** the refund is issued at the amount the existing refund pricing assigns to the reviewer's ground, and the entry records both the recommended and the chosen ground.
6. **Given** a queued recommendation, **When** the reviewer rejects it, **Then** no refund is issued, the order is unchanged, and the entry records the rejection and the reviewer's reason.
7. **Given** the system is on the recommend rung, **When** the recommendation is produced, **Then** no customer-facing reply announcing a refund is sent; the customer only learns that the request is under review.
8. **Given** the system is on the recommend rung, **When** a caller requests a refund through the direct refund endpoint or cancel-with-refund, **Then** the request is queued with the agent's assessed ground and the amount that ground prices to. If the assessment fails the existing checks, the request is queued with that failure recorded and no recommendation, and the rule-based fallback is not applied.

---

### User Story 3 - Operator moves between rungs (Priority: P3)

An operator selects which rung the system runs on and can tell which rung is active. Requests already in the review queue are not affected by a later rung change.

**Why this priority**: Rung selection is required for Stories 1 and 2 to be reachable at all, but the minimum form of it (a single setting) is small. Visibility and queue stability are refinements on top.

**Independent Test**: Switch the system across all four rungs, submit one request per rung, and confirm that each request is handled by the rung that was active when it arrived, and that queued items from an earlier rung remain reviewable after the switch.

**Acceptance Scenarios**:

1. **Given** no rung has been chosen, **When** the system starts, **Then** it runs on the rung that matches today's default behaviour, so existing deployments and tests see no change.
2. **Given** an operator selects rung 1, 2, 3, or 4, **When** a refund request arrives, **Then** it is handled by exactly that rung.
3. **Given** an operator supplies an unrecognised rung value, **When** the system resolves the active rung, **Then** it falls to the kill-switch rung (fail closed) and does not silently pick an automated rung.
4. **Given** items queued while on rung 3, **When** the operator moves to rung 4 or rung 1, **Then** those items stay in the queue with their recommendations and can still be approved or rejected.
5. **Given** the system is running on rung 4, **When** an operator sets a runtime override to rung 1, 2, or 3, **Then** the next refund request is handled by that rung, with no restart.
6. **Given** a runtime override to rung 2 is active, **When** an operator tries to override to rung 3 or 4, **Then** the request is refused, and the active rung stays at rung 2.
7. **Given** a runtime override is active, **When** an operator tries to override to a lower rung, **Then** the override moves down to that rung.
8. **Given** a runtime override is active, **When** the service restarts, **Then** the override is gone and the system runs on the configured rung.
9. **Given** any state, **When** an operator asks which rung is active, **Then** the system reports the active rung, the configured rung, and whether an override is in force.

---

### Edge Cases

- A reviewer approves a queued request but the order has since changed state (shipped, delivered, or cancelled by another path). The approval must go through the state machine; if the transition is no longer valid, the approval fails with the existing invalid-transition error and the queue entry stays open.
- A reviewer acts twice on the same entry (double click, retry). The second decision must not issue a second refund; the entry's first decision stands.
- The same customer submits the same refund request twice while the first is still queued. Both are queued as separate entries; approving one and then the other must not refund twice, because the second approval meets an already-cancelled order and is refused by the state machine.
- A refund request arrives for a PENDING order on rung 1 or 3. No payment has been captured, so the existing "cannot refund a PENDING order" rule applies before any queueing.
- The decision component is unavailable or returns an unparseable reply on rung 3. The agent's existing failure handling applies; the queued entry records that no usable recommendation was produced, and the reviewer still decides.
- A reviewer chooses a ground that is impossible for the order's current status (for example, "not received" on an order that never shipped). The approval is refused with the existing ground-validity rule and the entry stays open.
- The service restarts. The review queue lives in memory, like all other OrderMaster state, and is lost; this matches the project's no-persistence design and is recorded as an accepted limitation.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST support four allocation rungs (autonomous agent, agent recommends and human decides, rule-based processor, kill switch) and MUST run on exactly one rung at any time.
- **FR-002**: When no rung is configured, the system MUST behave exactly as it does today, so current tests and callers are unaffected.
- **FR-003**: When the configured rung value is not recognised, the system MUST operate on the kill-switch rung.
- **FR-004**: On the recommend rung, the system MUST run every step of the autonomous agent's path up to and including the decision validation and authorization checks, and MUST NOT execute the refund or change the order's status.
- **FR-005**: On the recommend rung, a request that passes every check MUST be recorded in the review queue with a recommendation holding the refund ground, the proposed amount, the reasoning, and the evidence products.
- **FR-006**: On the recommend rung, the recommended amount MUST come from the same pricing rule the autonomous rung uses, so that rung 3's recommendation and rung 4's executed refund match for the same inputs.
- **FR-007**: On the recommend rung, any guardrail, authorization, or low-retrieval-confidence trigger MUST route the request to the review queue exactly as rung 4 does, with its existing trigger.
- **FR-008**: On the kill-switch rung, the system MUST record every refund request in the review queue without consulting the agent, the refund rules, or any other automated decision component, and MUST NOT execute any refund or change any order's status.
- **FR-009**: Rungs 1 and 3 MUST apply to every refund entry point: the customer resolution-request endpoint, the direct refund endpoint, and the cancel-with-refund status change. No path may issue a refund on those rungs without a reviewer approval.
- **FR-009a**: On every rung, the existing not-found, invalid-transition, and "cannot refund a PENDING order" checks MUST run before a request is queued, and their responses MUST NOT change.
- **FR-009b**: On rung 3, the direct refund endpoint and cancel-with-refund MUST NOT apply the rule-based fallback when the agent assessment fails its checks. The request MUST be queued with the failure recorded.
- **FR-009c**: Status changes that do not involve a refund (advancing an order, or cancelling a PENDING order without a refund) MUST behave as today on every rung.
- **FR-010**: On rungs 1 and 3, the response to the requester MUST state that the request is under review and MUST include a reference to the queued entry.
- **FR-011**: The review queue MUST be the existing single hold-and-review destination; recommendation entries and kill-switch entries MUST be distinguishable from guardrail and authorization entries by their trigger.
- **FR-012**: A reviewer MUST be able to list open review entries and see, for each, the order, the request, the trigger, and any recommendation.
- **FR-013**: A reviewer MUST be able to approve an entry, either with the recommended ground or with a ground of the reviewer's choosing, and MUST be able to reject an entry with a stated reason.
- **FR-013a**: A reviewer approval MUST be carried out whatever rung is active, the kill switch included. The approval is the human decision, so it MUST NOT be queued again.
- **FR-014**: An approved entry MUST issue its refund through the existing order state machine transition, with the amount set by the existing refund pricing for the approved ground; the reviewer MUST NOT enter a free-form amount.
- **FR-015**: An approval MUST be refused, and the entry left open, if the approved ground is impossible for the order's current status or if the order can no longer transition to cancelled.
- **FR-016**: Each review entry MUST accept at most one final decision; repeated decisions on a decided entry MUST NOT issue a further refund.
- **FR-017**: Each review entry MUST record the rung that was active when it was created, and, once decided, the decision, the chosen ground, the reviewer's reason (for rejections), and the decision time.
- **FR-018**: Changing the active rung MUST NOT alter, remove, or auto-decide entries already in the queue.
- **FR-019**: Invalid state transitions triggered by a reviewer approval MUST return the existing invalid-transition error, unchanged.
- **FR-020**: Any endpoint covered by a published contract whose responses change under this feature MUST have its contract updated in the same change, and conformance MUST be shown by fuzzing against the updated contract. This includes the direct refund endpoint, which gains an "under review" response, and the resolution-request endpoint, which gains the new triggers.
- **FR-021**: The configured rung MUST set the starting rung. A runtime override MUST be able to move the active rung to any lower rung without a restart, and MUST refuse any request to move to a higher rung. A request for the active rung itself is accepted and changes nothing.
- **FR-022**: A runtime override MUST last only until the service restarts. Moving the active rung up MUST require changing the configured rung and restarting.
- **FR-023**: The system MUST report the active rung, the configured rung, and whether an override is in force.
- **FR-024**: A runtime override MUST apply to every request that arrives after the override is accepted.

### Key Entities

- **Allocation Rung**: The active operating mode. One of autonomous agent, recommend, rule-based, kill switch. Has a default and a fail-closed fallback.
- **Recommendation**: The agent's proposed outcome for one request on rung 3. Holds refund ground, proposed amount, reasoning, and evidence products. It is advisory and moves no money.
- **Review Entry**: An item in the single hold-and-review queue. Holds the order and tenant, the trigger (existing guardrail and authorization triggers, plus new "recommendation" and "kill switch" triggers), the request payload, the active rung at creation, an optional Recommendation, and, once decided, the Reviewer Decision.
- **Reviewer Decision**: The human outcome on one Review Entry. Approve (with chosen ground) or reject (with reason), plus decision time. At most one per entry.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On the kill-switch rung, 100% of refund requests end in the review queue and 0 refunds are issued without a reviewer approval. This is verified with a test set covering all three refund entry points and both refundable order statuses (CONFIRMED, SHIPPED).
- **SC-002**: On the recommend rung, 0 refunds are issued without a reviewer approval, across the same test set.
- **SC-003**: For every case in the existing autonomous-agent test set, the rung 3 recommendation's ground and amount equal the rung 4 executed ground and amount when the decision component output is held fixed.
- **SC-004**: A reviewer can see the recommendation for a queued request and record a decision in a single review step, with no need to re-run the agent or consult another record.
- **SC-005**: Repeating an approval on an already-decided entry issues 0 additional refunds in 100% of tested repeat attempts.
- **SC-006**: With no rung configured, the full existing test suite passes unchanged.
- **SC-007**: After a runtime override to the kill switch is accepted, 0 automated refunds are issued for requests arriving after it, with no restart.
- **SC-008**: 100% of attempts to override the rung upward are refused, and the active rung is unchanged after each refused attempt.

## Assumptions

- The ladder order shown in the Context table ranks rungs by how much authority the agent holds. Rung 3 sits above rung 2 because it still uses the agent; the system does not step between rungs automatically. Moving between rungs is always an operator action.
- "Same path as the autonomous agent" means the Resolution Agent pipeline from feature 003, including its input screening, plan commitment, tenant-scoped retrieval, decision validation, and authorization check. Rung 3 stops immediately before the order transition and the customer-facing refund reply.
- The review queue is the single hold-and-review destination introduced in feature 003, extended with new triggers. No second queue is created, which keeps that feature's single-destination requirement intact.
- Reviewers choose a refund ground, never a raw amount. The existing pricing rule stays the only path from a judgment to money.
- The rung-override control is new, and it is unauthenticated like the rest of OrderMaster. Restricting it to downward moves limits what an unauthorized caller can do: they can stop automated refunds, but they cannot turn them on. This is an explicit Principle II decision that the user approved on 2026-10-10.
- Changing how the direct refund endpoint and cancel-with-refund respond on rungs 1 and 3 is a deliberate contract change that the user approved on 2026-10-10. Callers who expect only an immediate "succeeded" outcome must handle "under review". With no rung configured, the default stays at today's behaviour, so nothing changes for callers until an operator moves down the ladder.
- The reviewer-facing list and decide actions are new capabilities. OrderMaster has no authentication or authorization by design, so reviewer identity is not verified; this is an accepted limitation and is surfaced here because reviewer actions move money.
- Notifying the customer of the reviewer's final decision is out of scope; OrderMaster has no external integrations (email, messaging).
- The review queue is in-memory and is lost on restart, consistent with the project's storage design.
- The customer-facing reply on rung 3 is a fixed "under review" acknowledgement, so the output guardrail has nothing new to screen.
