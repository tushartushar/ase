"""The single refund pipeline behind POST /orders/{id}/refund-requests (spec 005).

Steps, in order (research R3): tenant-scoped lookup; replay of an
already-refunded order; same-key replay of a held request; eligibility;
then, only when the customer sent a message, input screening, claim
extraction and plan commit, and tenant-scoped policy and history retrieval;
assessment through the RefundAssessor seam (fed the structured claim, never
raw text); usability check; pricing and decision validation; authorization;
reply composition and output screening; and finally the one write, through
order_router.update_status with a RefundGrant.

Every step that can hold a request runs before that write, so a held
request never moves money.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import HTTPException

import app.store as store
from app.models import Order, OrderStatus, RefundGrant, RefundGround, UpdateStatusRequest
from app.order_router import refund_ineligibility_detail, update_status
from app.refund_policy import Rejection, compute_amount, get_assessor, verify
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
class RefundOutcome:
    """What the single refund pipeline returns: refunded, or held for review."""

    kind: Literal["refunded", "held"]
    refund_id: Optional[str] = None
    amount: Optional[float] = None
    ground: Optional[RefundGround] = None
    reply: Optional[str] = None
    review_id: Optional[str] = None
    trigger: Optional[str] = None


def _refunded(order: Order) -> RefundOutcome:
    """The stored refund, replayed exactly as it was first reported (FR-008)."""
    return RefundOutcome(
        kind="refunded",
        refund_id=order.refund.refund_id,
        amount=order.refund.amount,
        ground=order.refund.ground,
        reply=order.refund.reply,
    )


def process_refund_request(
    order_id: str,
    tenant_id: str,
    message: Optional[str] = None,
    caption: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    *,
    extractor: Optional[ClaimExtractor] = None,
    composer: Optional[ReplyComposer] = None,
    assessor: Optional[RefundAssessor] = None,
) -> RefundOutcome:
    """The one refund pipeline behind POST /orders/{id}/refund-requests.

    Steps run in the order of research R3. Every step that can hold a request
    runs before the single write in step 14, so "held" always means no money
    moved. Raises tenancy.OrderNotVisible for a missing or foreign order, and
    HTTPException(422) for an order that cannot be refunded.
    """
    order = tenancy.get_order_for_tenant(order_id, tenant_id)  # 1

    if order.refund is not None:  # 2
        return _refunded(order)

    if idempotency_key is not None:  # 3
        for entry in resolution_store.hold_and_review:
            if entry.order_id == order.id and entry.idempotency_key == idempotency_key:
                return RefundOutcome(kind="held", review_id=entry.id, trigger=entry.trigger)

    detail = refund_ineligibility_detail(order)  # 4
    if detail is not None:
        raise HTTPException(status_code=422, detail=detail)

    def hold(trigger, payload) -> RefundOutcome:
        entry = escalate(trigger, payload, order_id=order.id, tenant_id=tenant_id, idempotency_key=idempotency_key)
        return RefundOutcome(kind="held", review_id=entry.id, trigger=entry.trigger)

    reason: Optional[str] = None
    history: list[Order] = []
    if message:
        if screen_input(f"{message} {caption or ''}"):  # 5
            return hold("input_guardrail", {"message": message, "caption": caption})

        claim = (extractor or rule_based_extractor())(order, message, caption)  # 6
        plan = build_plan(claim)  # committed: nothing below adds or reorders a step

        query = plan.steps[0].params["query"]  # 7
        has_corpus = bool(resolution_store.policy_chunks.get(tenant_id))
        if has_corpus and not retrieve_policy(tenant_id, query):
            return hold("low_confidence_retrieval", {"query": query})

        history = tenancy.list_customer_history(tenant_id, order)  # 8
        reason = claim.to_seam_text()

    assessment = (assessor or get_assessor())(order, reason)  # 9

    try:  # 10
        verify(assessment, order)
        if assessment.ground == RefundGround.NO_GROUND:
            raise Rejection("no_ground")
    except Rejection as rejected:
        return hold(
            "assessment_unusable",
            {"reasoning": assessment.reasoning, "ground": assessment.ground.value, "predicate": rejected.predicate},
        )

    decision = DecisionObject(  # 11
        tenant_id=tenant_id,
        order_id=order.id,
        customer_name=order.customer_name,
        ground=assessment.ground,
        reasoning=assessment.reasoning,
        evidence_products=assessment.evidence_products,
        amount=compute_amount(assessment.ground, order),
    )
    try:
        validate_decision(decision, order)
    except Rejection:
        return hold("schema_guardrail", {"decision": decision.model_dump(mode="json")})

    try:  # 12
        authorize_refund(order, tenant_id)
        validate_refund_amount(order, decision.amount)
    except (AuthorizationError, Rejection):
        return hold("authorization", {"decision": decision.model_dump(mode="json")})

    reply = (composer or template_reply_composer())(order, decision)  # 13
    if screen_output(reply, order, history):
        return hold("output_guardrail", {"decision": decision.model_dump(mode="json"), "reply": reply})

    grant = RefundGrant(amount=decision.amount, ground=decision.ground, reply=reply, idempotency_key=idempotency_key)
    try:  # 14
        updated = update_status(order.id, UpdateStatusRequest(status=OrderStatus.CANCELLED), grant=grant)
    except HTTPException:
        # Another request refunded this order between step 2 and here;
        # answer with its refund rather than an error (research R6).
        current = store.orders.get(order.id)
        if current is not None and current.refund is not None:
            return _refunded(current)
        raise
    return _refunded(updated)
