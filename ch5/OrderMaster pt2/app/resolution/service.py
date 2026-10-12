"""The single refund pipeline behind POST /orders/{id}/refund-requests (specs 005, 004),
and the reviewer actions on the requests it holds.

Pipeline steps, in order (005 research R3): tenant-scoped lookup; replay of
an already-refunded order; same-key replay of a held (or rejected) request;
eligibility; then the active rung's before_judging hook (app/rungs.py; the
kill switch holds here). Otherwise, only when the customer sent a message:
input screening, claim extraction and plan commit, and tenant-scoped policy
and history retrieval. Then assessment through the rung's assessor (fed the
structured claim, never raw text); usability check; pricing and decision
validation; authorization; then the rung's after_checks hook (recommend holds
here). Otherwise: reply composition and output screening, and finally the one
write, through order_router.update_status with a RefundGrant.

This function names no rung: what each rung does lives in app/rungs.py, and
a rung's hooks only return instructions, which are acted on here (spec 006).

Every step that can hold a request runs before that write, so a held
request never moves money. A reviewer approval (approve_entry) reaches the
same write through the same grant.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import HTTPException

import app.store as store
from app.ladder import active_policy
from app.models import Order, OrderStatus, RefundGrant, RefundGround, UpdateStatusRequest
from app.order_router import refund_ineligibility_detail, update_status
from app.refund_policy import Rejection, compute_amount, get_assessor, verify
from app.refund_seam import RefundAssessment, RefundAssessor

import app.resolution.store as resolution_store
import app.resolution.tenancy as tenancy
from app.resolution.authorization import AuthorizationError, authorize_refund, validate_refund_amount
from app.resolution.escalation import escalate
from app.resolution.extraction import ClaimExtractor, rule_based_extractor
from app.resolution.guardrails import screen_input, screen_output, validate_decision
from app.resolution.models import DecisionObject, HoldAndReviewEntry, ReviewerDecision
from app.resolution.planner import build_plan
from app.resolution.reply import ReplyComposer, template_reply_composer
from app.resolution.retrieval import retrieve_policy
from app.rungs import Hold, RequestContext


@dataclass
class RefundOutcome:
    """What the pipeline or a reviewer decision returns: refunded, held, or rejected."""

    kind: Literal["refunded", "held", "rejected"]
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
    # The rung is read once: its assessor and its hooks always agree, and an
    # override can only lower it (006 FR-006, 004 research R2).
    policy = active_policy()

    order = tenancy.get_order_for_tenant(order_id, tenant_id)  # 1

    if order.refund is not None:  # 2
        return _refunded(order)

    if idempotency_key is not None:  # 3
        for entry in resolution_store.hold_and_review:
            if entry.order_id == order.id and entry.idempotency_key == idempotency_key:
                if entry.decision is not None:
                    # Only a rejection gets here: an approval refunded the
                    # order, which step 2 already answered (004 FR-013a).
                    return RefundOutcome(kind="rejected", review_id=entry.id)
                return RefundOutcome(kind="held", review_id=entry.id, trigger=entry.trigger)

    detail = refund_ineligibility_detail(order)  # 4
    if detail is not None:
        raise HTTPException(status_code=422, detail=detail)

    def hold(trigger, payload, **extra) -> RefundOutcome:
        entry = escalate(
            trigger, payload, order_id=order.id, tenant_id=tenant_id,
            idempotency_key=idempotency_key, rung_name=policy.name, **extra,
        )
        return RefundOutcome(kind="held", review_id=entry.id, trigger=entry.trigger)

    def hold_from(instruction: Hold) -> RefundOutcome:
        return hold(instruction.trigger, instruction.payload, **instruction.extras)

    ctx = RequestContext(order=order, message=message, caption=caption)

    if (instruction := policy.before_judging(ctx)) is not None:  # e.g. the kill switch
        return hold_from(instruction)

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

    assessment = (assessor or get_assessor(policy))(order, reason)  # 9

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

    if (instruction := policy.after_checks(ctx, decision)) is not None:  # e.g. recommend
        return hold_from(instruction)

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


# ---------------------------------------------------------------------------
# Reviewer actions (spec 004 FR-007 to FR-015)
# ---------------------------------------------------------------------------

class EntryNotVisible(Exception):
    """The entry, or its order, does not exist for this tenant. Like
    tenancy.OrderNotVisible, deliberately one case for both."""


# Serialises "check undecided, execute, record" so approve and reject cannot
# both win. Always taken before update_status's transition lock; the pipeline
# never takes it (004 research R6).
_review_lock = threading.Lock()

REJECT_ONLY = frozenset({"input_guardrail", "authorization"})


def _find_entry(entry_id: str, tenant_id: str) -> tuple[int, HoldAndReviewEntry]:
    for index, entry in enumerate(resolution_store.hold_and_review):
        if entry.id == entry_id and entry.tenant_id == tenant_id:
            return index, entry
    raise EntryNotVisible(entry_id)


def _record(index: int, entry: HoldAndReviewEntry, decision: ReviewerDecision) -> None:
    resolution_store.hold_and_review[index] = entry.model_copy(update={"decision": decision})


def _conflict(detail: str) -> HTTPException:
    """A refusal that depends on the entry's or order's state, not on the
    request's shape: 409, so schema-valid requests are never answered 422.
    Invalid order transitions keep their 422 (Principle IV)."""
    return HTTPException(status_code=409, detail=detail)


def list_entries(tenant_id: str) -> list[HoldAndReviewEntry]:
    """Undecided entries of this tenant, oldest first."""
    entries = [e for e in resolution_store.hold_and_review if e.tenant_id == tenant_id and e.decision is None]
    return sorted(entries, key=lambda e: e.created_at)


def approve_entry(entry_id: str, tenant_id: str, ground: Optional[RefundGround] = None) -> RefundOutcome:
    """Approve a held entry: issue its refund through the single transition
    point, priced by the table for the approved ground (004 research R6)."""
    with _review_lock:
        index, entry = _find_entry(entry_id, tenant_id)
        try:
            order = tenancy.get_order_for_tenant(entry.order_id, tenant_id)
        except tenancy.OrderNotVisible:
            raise EntryNotVisible(entry_id)

        if entry.decision is not None:
            if entry.decision.kind == "reject":
                raise _conflict("This entry was already rejected.")
            return RefundOutcome(kind="refunded", refund_id=entry.decision.refund_id, amount=order.refund.amount,
                                 ground=entry.decision.ground, review_id=entry.id)

        if entry.trigger in REJECT_ONLY:
            raise _conflict(f"Entries held as {entry.trigger} can only be rejected.")
        if ground is None:
            if entry.recommendation is None:
                raise _conflict("A ground is required to approve this entry.")
            ground = entry.recommendation.ground
        if ground == RefundGround.NO_GROUND:
            raise _conflict("NO_GROUND cannot be approved; reject the entry instead.")
        if order.refund is not None:
            raise _conflict("This order has already been refunded; reject the entry instead.")
        detail = refund_ineligibility_detail(order)
        if detail is not None:
            raise HTTPException(status_code=422, detail=detail)
        try:
            verify(RefundAssessment(ground=ground), order)
        except Rejection as rejected:
            raise _conflict(f"The ground {ground.value} is not possible for this order ({rejected.predicate}).")

        decision = DecisionObject(
            tenant_id=tenant_id,
            order_id=order.id,
            customer_name=order.customer_name,
            ground=ground,
            reasoning="Approved by a reviewer.",
            amount=compute_amount(ground, order),
        )
        try:
            validate_decision(decision, order)
            authorize_refund(order, tenant_id)
            validate_refund_amount(order, decision.amount)
        except (Rejection, AuthorizationError):
            raise _conflict("The approved refund failed validation.")

        reply = template_reply_composer()(order, decision)
        if screen_output(reply, order, tenancy.list_customer_history(tenant_id, order)):
            raise _conflict("The customer reply was blocked by the output screen.")

        grant = RefundGrant(amount=decision.amount, ground=ground, reply=reply, idempotency_key=entry.idempotency_key)
        updated = update_status(order.id, UpdateStatusRequest(status=OrderStatus.CANCELLED), grant=grant)
        _record(index, entry, ReviewerDecision(kind="approve", ground=ground, refund_id=updated.refund.refund_id,
                                               decided_at=datetime.now(timezone.utc)))
        return RefundOutcome(kind="refunded", refund_id=updated.refund.refund_id, amount=updated.refund.amount,
                             ground=ground, reply=reply, review_id=entry.id)


def reject_entry(entry_id: str, tenant_id: str, reason: str) -> RefundOutcome:
    """Reject a held entry. The order is unchanged; the reason stays internal."""
    with _review_lock:
        index, entry = _find_entry(entry_id, tenant_id)
        if entry.decision is not None:
            if entry.decision.kind == "approve":
                raise _conflict("This entry was already approved.")
            return RefundOutcome(kind="rejected", review_id=entry.id)
        _record(index, entry, ReviewerDecision(kind="reject", reason=reason, decided_at=datetime.now(timezone.utc)))
        return RefundOutcome(kind="rejected", review_id=entry.id)
