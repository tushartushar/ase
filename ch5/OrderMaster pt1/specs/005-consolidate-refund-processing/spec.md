# Feature Specification: Consolidate Refund Processing

**Feature Branch**: `005-consolidate-refund-processing`

**Created**: 2026-10-10

**Status**: Draft

**Input**: User description: "We have multiple refund processing options. We need to consolidate them. Analyze all options, ask all relevant questions, and present options to consolidate refund processing."

## Current State: Refund Processing Inventory

The inventory below was taken from the code on 2026-10-10. Feature 004 (allocation ladder) is specified and has not been built.

### Entry points that can issue a refund

| ID | Entry point | Origin | Who calls it | Idempotent replay | Tenant check | When the assessment fails its checks |
|----|-------------|--------|--------------|-------------------|--------------|--------------------------------------|
| E1 | Status change to CANCELLED with the refund flag | Feature 001 | Internal or operator callers | No. The key is stored, but a repeat call gets the invalid-transition error | No | Silent fallback to the rules, giving a full refund |
| E2 | Direct refund endpoint (published contract) | Feature 002, a thin wrapper over E1 | External callers | Yes. A repeat key returns the original refund | No | Silent fallback to the rules, giving a full refund |
| E3 | Customer resolution request (published contract) | Feature 003 | Customers, in free text | No. A repeat request runs the decision component again, then fails at the state machine | Yes | Request goes to hold-and-review |

Bulk cancel is not a refund path. It skips any order that would need a refund.

### Decision strategies (one process-wide setting, shared by E1–E3)

| ID | Setting | What decides the refund ground | Amount |
|----|---------|--------------------------------|--------|
| S1 | `rules` (default) | Fixed rule: a CONFIRMED or SHIPPED order is refundable | Always 100% of the total |
| S2 | `agent` | A language model classifies the customer's reason into one of five grounds | 100%, 80%, or 0% depending on the ground |
| S3 | `off` | Nothing. The empty assessment fails its checks | Falls back to S1, so 100% |
| S4 | Pre-made assessment (test double) | Supplied by the caller | Depends on the supplied ground. E3 uses this internally to hand its decision to E1 |

### Findings

1. **Three entry points, three response shapes, three failure policies.** The same refund decision gives different outcomes depending on which door the request comes through. With S2, a rejected agent assessment becomes a full refund on E1/E2 and a held-for-review request on E3.
2. **`off` does not switch anything off.** S3 behaves identically to S1. An operator who sets `off` expecting refunds to stop still sees full refunds.
3. **A failed model pays more than a model that says "no ground".** On E1/E2 with S2, an unreadable model reply falls back to a 100% refund. A clean "no ground" answer passes every check and cancels the order with a 0% refund. On E3, the same "no ground" answer also cancels the order at 0% and tells the customer it was resolved.
4. **Tenant isolation applies to only one door.** E3 refuses cross-tenant refunds. E2 refunds any order whose identifier is known, whatever its tenant.
5. **Idempotency applies to only one door.** E2 honours replays. E1 stores the key and never reads it. E3 calls the model again on a repeat request before the state machine refuses it.
6. **Checks run more than once on E3.** The assessment validity check runs in the decision guardrail and again inside the state-machine transition. The "amount exceeds total" check runs twice, and the pricing table can never produce such an amount. Feature 003 placed some of this repetition on purpose as defence in depth.
7. **Feature 002's "full total only" rule no longer holds.** It was true under S1. Under S2, E2 already issues 80% and 0% refunds while its contract and spec still describe a full refund.
8. **Feature 004 (allocation ladder) is specified but not built.** It is out of scope for this feature (see Clarifications).
9. **E3 can move money and then report "escalated".** The refund is executed before the customer reply is screened. If the output guardrail blocks the reply, the caller receives a held-for-review response with no refund details, although the order is already cancelled and refunded.
10. **E3 can tell the customer "no refund applies" while issuing a full refund.** This happens with an empty assessment (mode `off`, or an unusable model reply under `agent`). The decision guardrail rebuilds the assessment as `assessed=True`, so the check passes. The reply is written from the resulting 0% decision. The state machine then sees the original empty assessment, falls back to the rules, and refunds the full total. This was confirmed on commit `8c0169e` with `ORDERMASTER_ASSESSOR=off`: a 200 response whose reply says "no refund applies" and whose refund amount is 5.0 on a 5.0 order. FR-005 (hold unusable assessments before pricing) and the removal of the rule-based fallback close it.

## Clarifications

### Session 2026-10-10

- Q: Which entry points survive consolidation? → A: Option C. The refund flag on the status change is retired, and the direct refund endpoint (E2) and the customer resolution endpoint (E3) are replaced by one refund endpoint with an optional customer message. After this feature there is exactly one public way to obtain a refund, and E2's machine callers inherit E3's guardrails and "held for review" responses.
- Q: What is the merged endpoint's shape? → A: A new path, `/orders/{id}/refund-requests`, with a fresh published contract. Both existing refund contracts are removed. Every caller of E2 and E3 migrates.
- Q: What happens when an assessment is missing, fails verification, or reports "no ground"? → A: The request is held for human review in the single hold-and-review destination. No money moves.
- Q: How does this relate to feature 004 (allocation ladder)? → A: Feature 004 is out of scope and is treated as if it did not exist. The focus is a clean consolidation of what is built today.
- Q: How is finding 9 fixed (refund executed, then reply blocked, then "escalated" reported)? → A: Option B. The customer reply is composed and screened before any money moves. A blocked reply holds the whole request, and nothing executes. "Held" therefore always means no refund was issued and the order is unchanged.
- Q: Which steps run when the request has no customer message? → A: Without a message, input screening, claim extraction, and policy and history retrieval are skipped. Assessment, verification, pricing, reply composition and output screening, decision validation, and tenant authorization still run.
- Q: What happens to a status change that still carries the old refund flag? → A: Any status change with `refunded: true` is refused with the existing 422, whatever the order's status, and the message names the refund endpoint. `refunded: false`, or no flag at all, behaves as FR-004 describes.
- Q: How is a repeat request handled while an earlier request for the same order is held? → A: A request with the same replay key gets the earlier outcome back (held or refunded) without being evaluated again. A request with a new key, or with no key, is evaluated from scratch. An already-refunded order always returns its original refund, whatever key is used.
- Q: How is a CONFIRMED or SHIPPED order with a zero total handled? → A: It is refused with the existing 422 at eligibility, before any decision component runs. "Zero total" means a total below 0.01: below that, the smallest-priced ground (80%) can round to a 0.00 refund.
- Q: What does a replay of a refunded order return? → A: Exactly the original response. The refund record also stores the ground and the screened reply, so a replay needs neither a new reply nor a second output screening.

## Target State

| Before | After |
|--------|-------|
| E1 status change with refund flag | Cancelling a CONFIRMED or SHIPPED order through the status change returns the existing invalid-transition error, which tells the caller to use the refund endpoint. Status changes without a refund (advancing an order, cancelling a PENDING order, bulk cancel) are unchanged. |
| E2 direct refund endpoint | Removed, along with its published contract. |
| E3 customer resolution endpoint | Removed, along with its published contract. |
| (none) | New refund-requests endpoint with a fresh published contract; the only public way to obtain a refund. |
| Three failure policies | One failure policy: hold for review (FR-005). |
| Mode `off` behaves as `rules` | Mode `off` holds every request for review. |
| Tenant check on E3 only | Tenant check on every refund (FR-007). |
| Replay protection on E2 only | Replay protection on every refund (FR-008). |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - One door for every refund (Priority: P1)

A customer writing in free text and an operator issuing a refund on a customer's behalf both use the same refund endpoint. The customer supplies a message; the operator may supply a short reason or nothing. Every request runs the same process: tenant check, replay checks, eligibility check, input screening (when a message is present), assessment, verification, pricing, reply composition and screening, routing, and execution through the state-machine transition point. The response either reports the refund or reports that the request is held for review.

**Why this priority**: Every finding in the inventory traces back to separate decision paths. A single door removes them in one move, and each refund rule then lives in one place.

**Independent Test**: For a fixed order and a fixed decision component output, submit a request with a customer message and a request without one. Confirm that both run the same checks in the same order, that the amount comes from the one pricing table, and that the response shape is the single merged shape.

**Acceptance Scenarios**:

1. **Given** a SHIPPED order owned by the caller's tenant and a decision component that returns "damaged", **When** a refund is requested with a customer message, **Then** the order is cancelled with a 100% refund and the response reports the refund and a customer reply.
2. **Given** the same order and mode `rules`, **When** a refund is requested with no message, **Then** the order is cancelled with a 100% refund and the response has the same shape as in scenario 1.
3. **Given** a request whose message matches an injection signature, **When** it is screened, **Then** it is held for review exactly as E3 holds it today, whoever the caller is.
4. **Given** a decision component whose output fails verification, or reports "no ground", **When** a refund is requested, **Then** the request follows the single failure policy (FR-005).
5. **Given** a PENDING, DELIVERED, or CANCELLED order with no refund, **When** a refund is requested, **Then** the existing refusal is returned and the decision component is not consulted.

---

### User Story 2 - The status change no longer issues refunds (Priority: P2)

A caller that today cancels a paid order through the status change with the refund flag gets a clear refusal pointing at the refund endpoint. Status changes that never involved money keep working as before.

**Why this priority**: Retiring the flag is what makes the single door the only door. It is a breaking change for feature 001 callers, so it must refuse clearly rather than fail silently.

**Independent Test**: Request each status change from each starting status, with and without the refund flag, and compare against the expected table: paid-order cancellation is refused with the invalid-transition error, and everything else is unchanged.

**Acceptance Scenarios**:

1. **Given** a CONFIRMED or SHIPPED order, **When** a caller requests cancellation through the status change, with or without the old refund flag, **Then** the existing invalid-transition error is returned, its message names the refund endpoint, and the order is unchanged.
2. **Given** a PENDING order, **When** a caller requests cancellation through the status change without the refund flag, **Then** the order is cancelled with no refund, as today.
3. **Given** an order in any status, **When** a caller sends a status change carrying `refunded: true`, **Then** the existing 422 is returned, its message names the refund endpoint, and the order is unchanged.
4. **Given** a list of orders, **When** bulk cancel runs, **Then** its results match today's results.

---

### User Story 3 - Refund modes mean what they say (Priority: P3)

An operator selects the refund mode. Each mode has one documented behaviour. A mode that disables automated assessment stops automated refunds.

**Why this priority**: Finding 2 lets an operator believe refunds are off while full refunds continue. With one door, fixing it needs one change.

**Independent Test**: Set each mode in turn, submit one request with a message and one without, and compare with the mode's documented behaviour.

**Acceptance Scenarios**:

1. **Given** mode `off`, **When** any refund is requested, **Then** no automated refund is issued and the request follows the single failure policy.
2. **Given** no mode configured, **When** a refund is requested, **Then** the decision matches today's default (rules, full refund).
3. **Given** an unrecognised mode value, **When** a refund is requested, **Then** no automated refund is issued.

---

### Edge Cases

- A CONFIRMED or SHIPPED order whose total is below 0.01. The refund request is refused with the existing 422 before the decision component runs, and the order is unchanged.
- A request with no message, for a tenant that has a policy corpus. Retrieval is skipped, so the request is not held for low retrieval confidence. Under mode `rules` it is refunded.
- A request with no message under mode `agent`. There is no claim to assess, so the assessment is empty and the request follows the single failure policy. Under mode `rules`, the rules do not read the message, so the result is a full refund.
- A repeat request for an already-refunded order, with or without a replay key. It returns the existing refund and does not consult the decision component.
- A client retries a held request after a network timeout, using the same replay key. It receives the same held response and review reference, and no second held entry is created.
- A customer resubmits a held request with a new key or no key. It is evaluated from scratch. If it passes, the order is refunded; if not, it creates a second held entry for the order.
- The same replay key is sent for two different orders. Keys are scoped to the order, so the two are treated as unrelated requests.
- A request from a tenant that does not own the order. It is refused with the not-found response, with no disclosure that the order exists.
- A request with no tenant, or a blank one. It is refused with the malformed-request response, as E3 refuses it today.
- A call to either removed path. It receives the framework's standard not-found response; no refund is issued.
- The same order refunded by two concurrent requests. Exactly one refund is recorded; the other caller receives the replay result.
- A held request whose order later changes state. Held entries are records only; this feature adds no reviewer action, so nothing executes from the queue.
- The output guardrail blocks the customer reply (finding 9). The reply is screened before execution, so the whole request is held with the existing `output_guardrail` trigger. No refund is issued and the order is unchanged. The held entry records the blocked reply together with the decision (ground and amount), so the review queue shows the refund that was withheld.
- The reply has been composed and passed screening, but execution then fails (for example, the order was cancelled by a concurrent request). The reply is discarded unsent. The caller receives the replay result or the existing invalid-transition error, and is never sent a reply announcing a refund that did not happen.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST expose exactly one public refund endpoint. Every refund decision MUST pass through one shared process: tenant check, replay of an already-refunded order, same-key replay, eligibility, input screening (when a message is present), assessment, verification, pricing, reply composition and output screening, routing (execute or hold), and execution through the state-machine transition point. Every check that can hold a request MUST run before execution, and nothing MAY hold a request after execution.
- **FR-002**: The single refund endpoint MUST be `/orders/{id}/refund-requests`, accepting a POST. It MUST require the caller's tenant. It MUST accept an optional replay key and an optional body holding a customer message and caption. The direct refund endpoint and the customer resolution endpoint MUST be removed.
- **FR-002a**: The endpoint MUST answer with exactly these outcomes:
  - **Refunded.** Returns the refund identifier, the amount, the ground, and the screened customer reply. The reply is always present.
  - **Held for review.** Returns the review reference and the trigger that caused the hold.
  - **Not found.** Returned when the order is missing or belongs to another tenant; the two cases are indistinguishable.
  - **Invalid.** The existing 422 response, returned for a malformed request or an order that cannot be refunded (PENDING, DELIVERED, CANCELLED without a refund, or a total below 0.01).
  - "Refunded" and "held" MUST NOT overlap. A "held" response MUST mean no refund was issued and the order is unchanged, and a "refunded" response MUST mean the refund is recorded on the order.
- **FR-003**: The customer message MUST be optional. When it is present it MUST be screened and converted into a structured claim before assessment, as E3 does today. When it is absent, input screening, claim extraction, and policy and history retrieval MUST be skipped, and the assessment receives no reason. Every later step (assessment, verification, pricing, reply composition and output screening, decision validation, tenant authorization) MUST still run. A message-less request MUST NOT be held as `low_confidence_retrieval`.
- **FR-004**: The status change MUST NOT issue refunds. Cancelling a CONFIRMED or SHIPPED order through it MUST return the existing invalid-transition error, with a message naming the refund endpoint. Any status change carrying `refunded: true` MUST be refused with the existing 422 and the same message, whatever the order's status and whatever status is requested, and the order MUST be unchanged. All other status changes and bulk cancel MUST behave as today.
- **FR-005**: When an assessment is missing, fails verification, or reports "no ground", the system MUST hold the request (FR-011) with the trigger `assessment_unusable`, MUST NOT issue a refund, and MUST NOT change the order. The rule-based fallback MUST NOT be applied anywhere.
- **FR-006**: Every refund amount MUST come from the one pricing table.
- **FR-007**: Every refund request MUST be refused with the not-found response when the caller's tenant does not own the order.
- **FR-008**: A refund request for an already-refunded order MUST return the original refund, whatever replay key it carries or omits. It MUST NOT consult the decision component or issue a second refund. The replayed response MUST equal the original "refunded" response field for field, including the ground and the reply text. It MUST NOT compose or screen a new reply.
- **FR-008a**: A request whose replay key matches an earlier request for the same order MUST return that earlier outcome (held, with the same review reference, or refunded). It MUST NOT be evaluated again, consult the decision component, or create a new held entry. Replay keys are scoped to the order.
- **FR-008b**: A request for an order that is not refunded, with a new replay key or none, MUST be evaluated from scratch, even if earlier requests for that order are held. Each such request that ends held creates its own held entry.
- **FR-009**: Each refund mode MUST have one documented behaviour. Mode `off` and any unrecognised mode MUST hold every request under FR-005 and MUST NOT issue automated refunds. With no mode configured, decisions MUST match today's default.
- **FR-010**: Order status MUST change only through the single state-machine transition point, and invalid transitions MUST keep the existing invalid-transition error.
- **FR-011**: Every held request MUST go to the single hold-and-review destination from feature 003.
- **FR-012**: Feature 004's rungs, review actions, and rung override are out of scope. This feature MUST NOT add any reviewer actions to the hold-and-review destination beyond what exists today.
- **FR-013**: A new published contract for the refund-requests endpoint MUST be added, and both existing refund contracts MUST be removed, in the same change. Conformance MUST be shown by fuzzing the new contract.
- **FR-014**: Feature 003's defence-in-depth checks (decision validation before action, tenant authorization at the action, output screening of the customer reply) MUST apply to every refund request.

### Key Entities

- **Refund Request**: What the single endpoint receives. It holds the order, the caller's tenant, an optional customer message and caption, and an optional replay key.
- **Refund Record**: The refund stored on the order. It holds the refund identifier, the amount, the refund time, the replay key (when one was supplied), the ground, and the screened reply. The ground and the reply are new; they let a replay reproduce the original response exactly.
- **Refund Decision**: The output of the shared process. It holds the ground, the amount, the reasoning, the evidence, and the outcome (refunded or held).
- **Refund Mode**: The operator-selected decision strategy (`rules`, `agent`, `off`). `off` holds every request.
- **Terms**: The "replay key" is the value of the `Idempotency-Key` header, stored as `idempotency_key` on both the Refund Record and the Hold-and-Review Entry. The "review reference" is returned as `review_id`.
- **Hold-and-Review Entry**: The existing single review-queue record from feature 003, with one added trigger, `assessment_unusable`. It also records the replay key of the request that created it, when one was supplied, so a same-key retry returns that entry.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Exactly one public endpoint can produce a refund. Every other endpoint, given every combination of starting status and request body, issues 0 refunds.
- **SC-002**: Across a test matrix of {message present, message absent} × each refund mode × each assessment outcome (five grounds, failed verification, unavailable decision component), every cell's outcome matches the documented behaviour of its mode.
- **SC-003**: Under mode `off`, 0 automated refunds are issued across the matrix.
- **SC-004**: Replaying each request in the matrix with its original key issues 0 additional refunds, creates 0 additional held entries, and makes 0 additional calls to the decision component. This applies whether the original outcome was refunded or held. Every replayed "refunded" response is identical to the original in 100% of cases.
- **SC-005**: Cross-tenant requests issue 0 refunds.
- **SC-006**: Changing the price of one ground in a test changes the amount on every refund in the matrix that has that ground, with no other edit.
- **SC-007**: The new refund-requests contract passes schema fuzzing with no failures.
- **SC-008**: Across every test that ends in a "held" response, including one per hold trigger, 0 orders change status and 0 refunds are recorded. Across every test that ends in "refunded", 100% of orders carry the reported refund identifier and amount.

## Assumptions

- **Breaking changes the user approved (2026-10-10).** These are: removal of the refund flag from the status change, removal of both published refund contracts, and a new refund-requests endpoint. Callers of features 001, 002, and 003 must migrate.
- **Feature 004 is set aside.** Its spec stays in the repository unchanged. It describes E1–E3, which this feature removes, so it is stale once this feature lands and would need rewriting before anyone builds it.
- **One trigger for unusable assessments.** Missing assessments, failed verification, and "no ground" all use the single new trigger `assessment_unusable`. The existing `schema_guardrail` trigger stays reserved for a malformed decision (for example, an amount above the order total).
- **The new endpoint keeps E3's 404 behaviour.** A missing order and another tenant's order return the same not-found response, so no cross-tenant existence is disclosed.
- **Hard cut-over.** The old entry points stop issuing refunds in the same change that adds the merged endpoint, with no deprecation period. OrderMaster keeps state in memory and has no deployment history in this repository, so there is no stored traffic to migrate.
- **"No ground" counts as a failed assessment.** It no longer cancels the order at 0% (finding 3).
- **Replay works at two levels (finding 5).** Once an order is refunded, its refund record answers every later request, whatever the key. Before that, the replay key ties retries to an earlier held outcome (FR-008, FR-008a, FR-008b).
- **Pricing values are unchanged** (100% for shipment problems, 80% for change of mind). Feature 002's "full total only" statement is superseded along with its contract.
- **A reply is generated and screened for every request that would be refunded, before execution.** Operator callers receive it too and may ignore it. The reply is built from the decision (ground and amount) and does not quote the refund identifier, which exists only after execution. The identifier travels in the response, outside the reply text.
- **Refunds withheld by a blocked reply cannot be released yet (accepted limitation).** The user chose this on 2026-10-10. This feature adds no reviewer actions, so a request held because its reply was blocked stays in the queue until a later feature adds a release path, or the customer submits again and gets a clean reply. The rule that "held" always means no money moved was judged worth that delay.
- **Feature 003's test of the output guardrail must change.** It currently expects "escalated" and never checks the order. Under this feature it must also assert that the order is unchanged and no refund is recorded.
- **Constitution compliance for the plan.** Principle I requires transitions through `update_status`, but the public status change will no longer carry a refund. The plan must show how the refund endpoint still cancels through that single transition point without re-exposing the refund flag publicly. Principle IV is unaffected, because the refusal in FR-004 uses the existing 422.
- **Zero-total paid orders cannot be cancelled (accepted limitation, chosen by the user on 2026-10-10).** A CONFIRMED or SHIPPED order with a total below 0.01 is refused by the refund endpoint. The status change also refuses to cancel any CONFIRMED or SHIPPED order (FR-004). Such an order can still advance to DELIVERED, or be deleted. Allowing a 0.00 refund was considered and rejected.
- **No new infrastructure.** No database, queue, or authentication is added.
- **The tenant is self-asserted.** The caller states its own tenant, and nothing verifies it, consistent with the constitution's no-authentication principle. FR-007 stops accidental cross-tenant refunds and disclosure through ordinary use. It does not stop a caller that deliberately claims another tenant's identity.
