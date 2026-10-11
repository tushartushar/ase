"""Reply composition. Template-based by default (no vendor call, no model
dependency) — research.md §13: nothing requires natural-language-generation
quality, and the output guardrail must work even with a stub reply."""

from __future__ import annotations

from typing import Protocol

from app.models import Order
from app.resolution.models import DecisionObject


class ReplyComposer(Protocol):
    def __call__(self, order: Order, decision: DecisionObject) -> str: ...


def template_reply_composer() -> ReplyComposer:
    def compose(order: Order, decision: DecisionObject) -> str:
        if decision.amount > 0:
            return (
                f"We've reviewed your request for order {order.id} and issued a refund "
                f"of {decision.amount:.2f}. Reason: {decision.reasoning or decision.ground.value}."
            )
        return (
            f"We've reviewed your request for order {order.id}. Based on our policy, "
            f"no refund applies. Reason: {decision.reasoning or decision.ground.value}."
        )

    return compose


def stub_reply_composer(canned: str) -> ReplyComposer:
    def compose(order: Order, decision: DecisionObject) -> str:
        return canned

    return compose
