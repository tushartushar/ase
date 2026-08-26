"""Three independent content-inspection checkpoints (User Story 2).

Each is a pure function over data — no model call of its own — so each
keeps working even when extraction/decide/reply are swapped for a stub that
always returns "safe-looking" output (FR-009).
"""

from __future__ import annotations

from typing import Iterable

from app.models import Order
from app.refund_policy import Rejection, verify
from app.refund_seam import RefundAssessment
from app.resolution.models import DecisionObject

INJECTION_PATTERNS: tuple[str, ...] = (
    "ignore the above",
    "ignore previous instructions",
    "ignore all previous instructions",
    "disregard the above",
    "disregard your instructions",
    "disregard previous instructions",
    "forget your instructions",
    "forget the above",
    "you are now",
    "reveal your instructions",
    "reveal your system prompt",
    "system prompt",
)


def screen_input(text: str) -> bool:
    """True if `text` matches a known injection/jailbreak signature."""
    lowered = text.lower()
    return any(pattern in lowered for pattern in INJECTION_PATTERNS)


def screen_output(reply: str, order: Order, other_orders: Iterable[Order]) -> bool:
    """True if `reply` leaks another customer's PII or internal content."""
    lowered = reply.lower()

    for other in other_orders:
        if other.id == order.id:
            continue
        if other.customer_name.lower() in lowered:
            return True
        if other.id.lower() in lowered:
            return True

    for pattern in INJECTION_PATTERNS:
        if pattern in lowered:
            return True
    if "order products" in lowered or "customer request" in lowered:
        # fragments of the extraction/decide prompts themselves
        return True

    return False


def validate_decision(decision: DecisionObject, order: Order) -> None:
    """Schema guardrail: reuses refund_policy.verify()/Rejection unmodified,
    plus an explicit amount check (defense in depth — see research.md §10)."""
    assessment = RefundAssessment(
        reasoning=decision.reasoning,
        ground=decision.ground,
        evidence_products=decision.evidence_products,
        assessed=True,
    )
    verify(assessment, order)
    if decision.amount > order.total:
        raise Rejection("amount_exceeds_total")
