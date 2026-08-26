"""The fixed plan: a hardcoded 4-step pipeline, not a model-driven tool loop.

Only step *parameters* are data-driven (from the structured claim); the step
names and their order are a compile-time constant. This is what makes
step-injection (FR-002) a structural impossibility rather than a prompted-
against behavior — see research.md §1.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.resolution.models import StructuredClaim

STEP_NAMES: tuple[str, ...] = ("retrieve_policy", "retrieve_history", "decide", "act")


@dataclass(frozen=True)
class PlanStep:
    name: str
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Plan:
    steps: tuple[PlanStep, ...]


def build_plan(claim: StructuredClaim) -> Plan:
    """Always the same 4 steps, in the same order. Only `params` vary."""
    return Plan(
        steps=(
            PlanStep("retrieve_policy", {"query": claim.reason}),
            PlanStep("retrieve_history", {}),
            PlanStep("decide", {"claim_text": claim.to_seam_text()}),
            PlanStep("act", {"requested_remedy": claim.requested_remedy}),
        )
    )
