"""Every rung of the refund allocation ladder, each defined in one place (spec 006).

Two concepts, kept apart:

- An **assessor** answers "what is the refund ground?". It returns a judgment
  (app.refund_seam.RefundAssessment), never an action, and knows nothing
  about rungs. Assessors live in app/refund_assessors.py.
- A **rung** answers "who has authority, and does the system act?". It pairs
  an assessor (or none) with what happens at the pipeline's two fixed
  decision points: before judging, and after all checks.

A rung's hooks return a Hold (an instruction) or None; they never hold, pay
or reply themselves. app/resolution/service.py stays the only place that
does, so every check that can hold a request still runs before the single
write (spec 005).

LADDER lists the rungs from bottom to top; a rung's position is its index
plus one, and only the ladder's order defines "up" and "down" for the
override. To add a rung or an assessor, see
specs/006-refactor-rungs-assessors/contracts/rung-policy.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.models import Order
from app.refund_assessors import agent_assessor, rule_based_assessor
from app.refund_seam import RefundAssessor
from app.resolution.guardrails import screen_input
from app.resolution.models import DecisionObject, Recommendation


@dataclass(frozen=True)
class RequestContext:
    """What a rung may read about the request."""

    order: Order
    message: Optional[str]
    caption: Optional[str]


@dataclass(frozen=True)
class Hold:
    """A rung's instruction to hold the request for review."""

    trigger: str
    payload: dict
    extras: dict = field(default_factory=dict)


class RungPolicy:
    """The default rung: judge with its assessor, then let the pipeline act."""

    name: str
    config_values: tuple[str, ...]

    def assessor(self) -> Optional[RefundAssessor]:
        raise NotImplementedError

    def before_judging(self, ctx: RequestContext) -> Optional[Hold]:
        return None

    def after_checks(self, ctx: RequestContext, decision: DecisionObject) -> Optional[Hold]:
        return None


class KillSwitch(RungPolicy):
    """Rung 1: nothing automated decides; every eligible request waits for a human."""

    name = "kill_switch"
    config_values = ("off",)

    def assessor(self) -> Optional[RefundAssessor]:
        return None

    def before_judging(self, ctx: RequestContext) -> Optional[Hold]:
        # The pattern screen only flags; it does not change the trigger (004 FR-003).
        flag = screen_input(f"{ctx.message or ''} {ctx.caption or ''}")
        return Hold("kill_switch", {"message": ctx.message, "caption": ctx.caption}, {"suspected_injection": flag})


class Rules(RungPolicy):
    """Rung 2: fixed rules decide and the system pays at once."""

    name = "rules"
    config_values = ("rules",)

    def assessor(self) -> Optional[RefundAssessor]:
        return rule_based_assessor()


class Recommend(RungPolicy):
    """Rung 3: the agent recommends; a human reviewer decides."""

    name = "recommend"
    config_values = ("recommend",)

    def assessor(self) -> Optional[RefundAssessor]:
        return agent_assessor()

    def after_checks(self, ctx: RequestContext, decision: DecisionObject) -> Optional[Hold]:
        recommendation = Recommendation(
            ground=decision.ground,
            amount=decision.amount,
            reasoning=decision.reasoning,
            evidence_products=decision.evidence_products,
        )
        # The reviewer sees the request as the customer sent it (004 FR-007).
        return Hold("recommendation", {"message": ctx.message, "caption": ctx.caption}, {"recommendation": recommendation})


class Agent(RungPolicy):
    """Rung 4: the agent decides and the system pays at once."""

    name = "agent"
    config_values = ("agent",)

    def assessor(self) -> Optional[RefundAssessor]:
        return agent_assessor()


LADDER: tuple[RungPolicy, ...] = (KillSwitch(), Rules(), Recommend(), Agent())
