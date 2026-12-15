# Phase 0 Research: Resolution Agent data-layer controls

All items below were open design questions in the spec (mechanism, not requirement, choices — appropriately left to planning) or facts confirmed against the actual codebase. Each follows Decision / Rationale / Alternatives considered.

## 1. Plan-then-execute mechanism

**Decision**: The plan is a hardcoded Python function pipeline (`app/resolution/planner.py`, `service.py`) with four fixed calls in fixed order — retrieve policy → retrieve history → decide → act. Nothing about *which* functions run or in what order is decided at request time; only their *arguments* (drawn from the structured claim) vary per request.

**Rationale**: FR-002 requires that no later input can insert, remove, or reorder a step. A dynamic agent loop where a model chooses which tool to call next can only be *prompted* not to add a step — that's not a structural guarantee. A hardcoded call sequence makes step-injection a type error, not a policy the model might violate. This is also the cheapest possible implementation, matching the Q1 "minimum necessary" sizing decision.

**Alternatives considered**: A model-driven tool-use loop (OpenAI/Anthropic-style function calling where the model selects the next tool) — rejected because it cannot structurally guarantee FR-002; any guarantee would rest on prompting, which the spec explicitly says is insufficient ("This must be an actual removal... not an instruction asking a model to ignore it" — the same standard applies to step order).

## 2. Structured-claim extraction

**Decision**: Extraction is implemented as an interchangeable strategy (`app/resolution/extraction.py`), mirroring `app/refund_assessors.py`'s exact shape: a `rule_based_extractor()` (regex/keyword heuristics, default, no vendor dependency), an `agent_extractor()` (constrained-JSON prompt over the existing `anthropic` client wrapper), and a `stub_extractor()` for tests. Signature: `extract(message: str, caption: Optional[str]) -> StructuredClaim`.

**Rationale**: Section 0 of the source spec explicitly asks to favor whatever pattern the existing codebase already uses over introducing something new. `refund_assessors.py` already established exactly this three-way strategy pattern (rule-based / LLM / stub) for an analogous "turn ambiguous input into a structured decision" problem, including the `pytest.importorskip("anthropic")` isolation that keeps the test suite runnable without the vendor SDK installed. Reusing the shape means FR-009 ("guardrails must catch violations even with a model stub that always looks safe") is nearly free — the stub strategy already exists as a first-class citizen, not a test-only hack.

**Alternatives considered**: A single LLM-only extractor — rejected, no offline-testable path and breaks the project's established isolation pattern.

## 3. Feeding the structured claim through the *unchanged* refund-assessment seam

**Decision**: `RefundAssessor.__call__(order: Order, reason: Optional[str])` (`app/refund_seam.py`) is not modified. The decide step calls it with `reason=claim.to_seam_text()`, a deterministic string built only from `claim.item`, `claim.reason`, and `claim.requested_remedy` — never the customer's original message.

**Rationale**: FR-005 requires "the same interface, same three implementations still swappable" — the spec is explicit that this seam must stay untouched. Serializing the claim into the existing `reason: Optional[str]` parameter satisfies "fed the structured claim instead of raw text" (the *content* changes; the *interface* doesn't) without touching `refund_seam.py`, `refund_policy.py`, or any existing assessor.

**Alternatives considered**: Changing `RefundAssessor`'s signature to accept a `StructuredClaim` object directly — rejected, spec explicitly forbids changing the interface; would also ripple into `refund_policy.get_assessor`, `order_router.update_status`, and every existing test that constructs a `stub_assessor`.

## 4. Tenant field on `Order`

**Decision**: `Order.tenant_id: str = "default"` and `CreateOrderRequest.tenant_id: str = "default"` — optional, defaulted, additive fields.

**Rationale**: Neither `POST /orders` nor `PATCH /orders/{id}/status` is contract-bound (only `/orders/{id}/refund` has a published OpenAPI file), so there's no external-contract obligation here — but making `tenant_id` *required* would still break every existing test and caller that constructs an order without it, which is an unnecessary blast radius for a feature whose own clarification (Q1) committed to minimum-necessary scope. A default preserves 100% of existing behavior and test coverage; new Resolution Agent tests exercise real, distinct tenant IDs explicitly.

**Alternatives considered**: Required field — rejected as unnecessary breakage; a separate `Tenant` entity/table — rejected, over-built for a feature that only ever needs an opaque scoping string (Principle V: no premature abstraction).

## 5. Tenant identity per request

**Decision**: Already settled by clarification (spec Session 2026-08-21, Q2) — a caller-supplied `X-Tenant-Id` request header, trusted as-is, mirroring the existing `Idempotency-Key` header on `POST /orders/{id}/refund`.

**Rationale**: Consistent with an existing, already-reviewed convention in this exact codebase; adds no authentication mechanism (Principle II).

## 6. "Customer history"

**Decision**: Already settled by clarification (Q4) — other orders in `store.orders` sharing the requesting tenant's `tenant_id` and the same `customer_name` as the order under resolution. No new entity.

## 7. Policy document storage and "retrieval"

**Decision**: `app/resolution/store.py` holds `policy_chunks: dict[str, list[PolicyChunk]]` keyed by `tenant_id`. `retrieve_policy(tenant_id, query)` filters to `policy_chunks[tenant_id]` as the *first* step of the lookup (a dict key lookup, not a post-filter over a global list — satisfies FR-004's "mandatory condition of the query itself"), then does substring/keyword scoring over each chunk's text, and drops any chunk whose `tenant_id`/`version`/`ingested_at` fields are unset before scoring (fail-closed, FR-012).

**Rationale**: Q1 committed this feature to the minimum infrastructure each acceptance criterion requires. A real vector index or embedding-based similarity search is an external dependency (Principle II forbids adding one without a separate, explicit decision beyond what this feature's clarification already covers) and none of the acceptance criteria require semantic search specifically — they require *structural* tenant isolation and *structural* provenance fail-closing, both of which a keyword-matched, dict-keyed-by-tenant store demonstrates equally well and far more cheaply.

**Alternatives considered**: A real vector database / embedding API — rejected per Q1 and Principle II; would be the single largest violation of "deliberate simplicity" in this entire feature for no acceptance-criterion benefit.

## 8. Retrieval-quality "deploy gate"

**Decision**: `app/resolution/eval_retrieval.py` defines a small held-out `(tenant_id, query, expected_chunk_id)` set and `run_eval() -> EvalResult`. `app/tests/test_resolution_eval_gate.py` asserts the result meets a precision/recall threshold — so running the existing `pytest` suite *is* the gate, since this repo has no CI workflow to hook a real deploy check into.

**Rationale**: Matches Q1's "runnable eval script... instead of a hosted CI pipeline" sizing. FR-013's acceptance criterion (SC-007: "a deliberately introduced regression... blocks the deploy") is satisfiable today by "blocks `pytest`" — standing up an actual CI workflow (GitHub Actions or similar) is a separate, larger decision (adding a new dependency/process to the repo) not required by any functional requirement here.

**Alternatives considered**: Standing up a real CI workflow file — rejected as out of scope; noted as a natural follow-up if the project later adds CI.

## 9. Hold-and-review destination

**Decision**: `app/resolution/escalation.py` — a single module-level `hold_and_review: list[HoldAndReviewEntry]` and one `escalate(trigger, payload) -> HoldAndReviewEntry` function, called by every guardrail/authorization rejection/low-confidence-retrieval path.

**Rationale**: FR-014 requires exactly one destination. The source spec's own note says "a stub is fine, it can log and hold." Nothing in any acceptance criterion requires a review UI or workflow engine.

## 10. Schema guardrail reuses `refund_policy.verify`/`Rejection`

**Decision**: The schema guardrail (FR-008) is `refund_policy.verify(assessment, order)` (existing, unmodified) plus one additional explicit check: `decision.amount <= order.total`, even though `compute_amount()`'s `GROUND_VALUE` table already structurally guarantees this (every ratio is ≤ 1.0). Both checks raise the existing `Rejection` type.

**Rationale**: `verify()` already implements "assessed must be true," "evidence products must be on the order," and "ground must be possible for this order status" — exactly the malformed/missing-field half of FR-008. The explicit amount check is defense-in-depth: it stays true even if `GROUND_VALUE` is edited in the future to allow a ratio > 1.0, matching User Story 3's requirement that this check "must not assume the guardrail already caught it." Reusing `verify`/`Rejection` also means the schema guardrail needs no new exception type.

**Alternatives considered**: A brand-new schema-validation module duplicating `verify()`'s logic — rejected, direct violation of "favor existing pattern" and needlessly duplicates already-tested logic.

## 11. Authorization check at the tool boundary

**Decision**: `app/resolution/authorization.py` exposes two separate functions, both called *inside* the "act" step immediately before the in-process call to `update_status`, independent of whatever the schema guardrail or decide step already concluded: `authorize_refund(order, tenant_id)` (the actual resource-level authorization decision — does the requesting tenant own this order?) and `validate_refund_amount(order, amount)` (a business-invariant bounds check, not authorization — kept separate and raising `refund_policy.Rejection`, the same exception type the schema guardrail already uses for the identical condition, since it's the same *kind* of check, just re-verified at a different point for defense in depth). They were originally one function (`authorize_refund(order, tenant_id, amount)`) but calling the amount check "authorization" was a misnomer, corrected post-implementation.

**Rationale**: FR-010 and User Story 3 require this to hold even if upstream reasoning is wrong; it must not be "the same check called twice from the same code path" but a genuinely independent gate sitting at the point of execution.

## 12. New endpoint shape and cross-tenant 404s

**Decision**: `POST /orders/{id}/resolution-requests`, header `X-Tenant-Id` (required), body `{message: string, caption?: string}`. If `order.tenant_id != X-Tenant-Id`, the endpoint returns **404** (not 403), so a caller cannot distinguish "order doesn't exist" from "order belongs to another tenant."

**Rationale**: Matches the existing `404` convention already used for "order not found" elsewhere in `order_router.py`; avoids a cross-tenant existence-disclosure side channel, which is directly in the spirit of User Story 1's tenant-isolation requirement even though the spec doesn't name this specific HTTP-status choice.

## 13. Reply composition

**Decision**: `app/resolution/reply.py` provides a template-based (non-LLM) reply composer by default, selected via the same strategy-seam shape as extraction/decide.

**Rationale**: No functional requirement asks for a natural-language-generation quality bar; FR-009 requires the output guardrail work "even when the underlying model is replaced with a stub that always returns safe-looking output" — a template composer already satisfies that trivially and needs no vendor call at all for the default path, keeping the feature's dependency footprint at zero new packages.

## Outstanding follow-ups (explicitly not resolved by this plan)

- Standing up a real CI workflow — the eval "gate" here is a pytest test, not a hosted pipeline; if the project later adds CI, wire `test_resolution_eval_gate.py` (and the rest of the suite) into it.

**Resolved after initial planning**: selecting and integrating a schema-fuzzing tool for `api/refund.openapi.yaml` *and* the new `api/resolution.openapi.yaml` (Constitution Principle VII) was originally deferred here as a follow-up, but `/speckit-analyze` flagged an unresolved MUST-principle gap with no task as CRITICAL. It's now tasks.md T030, in scope for this feature rather than deferred.
