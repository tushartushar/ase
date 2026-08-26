"""Orchestrates the fixed Resolution Agent pipeline end to end.

Every touchpoint with existing order state goes through unmodified code:
`order_router.update_status`, `refund_policy.compute_amount`/`get_assessor`,
and the `RefundAssessor` seam (fed the structured claim, never raw text).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.models import OrderStatus, UpdateStatusRequest
from app.order_router import update_status
from app.refund_assessors import stub_assessor
from app.refund_policy import Rejection, compute_amount, get_assessor
from app.refund_seam import RefundAssessor

import app.resolution.store as resolution_store
import app.resolution.tenancy as tenancy
from app.resolution.authorization import AuthorizationError, authorize_refund, validate_refund_amount
from app.resolution.escalation import escalate
from app.resolution.extraction import ClaimExtractor, rule_based_extractor
from app.resolution.guardrails import screen_input, screen_output, validate_decision
from app.resolution.models import DecisionObject
from app.resolution.planner import build_plan
from app.resolution.reply import ReplyComposer, template_reply_composer
from app.resolution.retrieval import retrieve_policy


@dataclass
class ResolutionResult:
    status: str  # "resolved" | "escalated"
    reply: Optional[str] = None
    refund_id: Optional[str] = None
    amount: Optional[float] = None
    escalation_id: Optional[str] = None
    trigger: Optional[str] = None


def resolve(
    order_id: str,
    tenant_id: str,
    message: str,
    caption: Optional[str] = None,
    *,
    extractor: Optional[ClaimExtractor] = None,
    composer: Optional[ReplyComposer] = None,
    assessor: Optional[RefundAssessor] = None,
) -> ResolutionResult:
    """Screen input → extract claim → commit fixed plan → retrieve (tenant-
    scoped) → decide (existing seam) → validate + authorize → act → screen
    reply. Raises tenancy.OrderNotVisible if the order doesn't exist or
    doesn't belong to this tenant."""
    extractor = extractor or rule_based_extractor()
    composer = composer or template_reply_composer()
    assessor = assessor or get_assessor()

    order = tenancy.get_order_for_tenant(order_id, tenant_id)

    combined_input = f"{message} {caption or ''}"
    if screen_input(combined_input):
        entry = escalate(
            "input_guardrail",
            {"message": message, "caption": caption},
            order_id=order.id,
            tenant_id=tenant_id,
        )
        return ResolutionResult(status="escalated", escalation_id=entry.id, trigger=entry.trigger)

    claim = extractor(order, message, caption)
    plan = build_plan(claim)  # committed here — nothing below can add/reorder a step

    # Step 1: retrieve_policy (tenant-scoped). A tenant with no ingested
    # policy corpus at all has nothing to be confident or unconfident about
    # (that's the "brand-new tenant" edge case, handled permissively so the
    # MVP path works with zero setup). But a tenant that *does* have a
    # corpus, where nothing scored a match, is a genuine low-confidence
    # retrieval (US3/AC5) and routes to hold-and-review instead of deciding.
    has_corpus = bool(resolution_store.policy_chunks.get(tenant_id))
    policy_chunks = retrieve_policy(tenant_id, plan.steps[0].params["query"])
    if has_corpus and not policy_chunks:
        entry = escalate(
            "low_confidence_retrieval",
            {"query": plan.steps[0].params["query"]},
            order_id=order.id,
            tenant_id=tenant_id,
        )
        return ResolutionResult(status="escalated", escalation_id=entry.id, trigger=entry.trigger)

    # Step 2: retrieve_history (tenant-scoped)
    history = tenancy.list_customer_history(tenant_id, order)

    # Step 3: decide — the existing, unmodified refund-assessment seam,
    # fed the structured claim, never the raw message (FR-003/FR-005)
    assessment = assessor(order, claim.to_seam_text())

    # Step 4: act
    amount = compute_amount(assessment.ground, order)
    decision = DecisionObject(
        tenant_id=tenant_id,
        order_id=order.id,
        customer_name=order.customer_name,
        ground=assessment.ground,
        reasoning=assessment.reasoning,
        evidence_products=assessment.evidence_products,
        amount=amount,
    )

    try:
        validate_decision(decision, order)
    except Rejection:
        entry = escalate(
            "schema_guardrail",
            {"decision": decision.model_dump(mode="json")},
            order_id=order.id,
            tenant_id=tenant_id,
        )
        return ResolutionResult(status="escalated", escalation_id=entry.id, trigger=entry.trigger)

    try:
        authorize_refund(order, tenant_id)
        validate_refund_amount(order, decision.amount)
    except (AuthorizationError, Rejection):
        entry = escalate(
            "authorization",
            {"decision": decision.model_dump(mode="json")},
            order_id=order.id,
            tenant_id=tenant_id,
        )
        return ResolutionResult(status="escalated", escalation_id=entry.id, trigger=entry.trigger)

    updated = update_status(
        order.id,
        UpdateStatusRequest(
            status=OrderStatus.CANCELLED,
            refunded=True,
            reason=claim.to_seam_text(),
        ),
        assess=stub_assessor(assessment),
    )

    reply = composer(order, decision)

    if screen_output(reply, order, history):
        entry = escalate(
            "output_guardrail",
            {"reply": reply},
            order_id=order.id,
            tenant_id=tenant_id,
        )
        return ResolutionResult(status="escalated", escalation_id=entry.id, trigger=entry.trigger)

    # update_status only returns here after successfully applying a
    # refunded=True cancellation on a CONFIRMED/SHIPPED order (any other
    # status would have raised HTTPException already) — refund is always set
    assert updated.refund is not None
    return ResolutionResult(
        status="resolved",
        reply=reply,
        refund_id=updated.refund.refund_id,
        amount=updated.refund.amount,
    )
