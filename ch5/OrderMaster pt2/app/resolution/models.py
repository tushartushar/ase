from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.refund_seam import RefundGround


class StructuredClaim(BaseModel):
    """The parsed representation of a customer's request.

    Replaces the raw customer text for every step after extraction.
    """

    item: str = ""
    reason: str = ""
    requested_remedy: str = ""

    def to_seam_text(self) -> str:
        """Deterministic serialization fed to the unchanged RefundAssessor seam.

        Never the customer's raw message — only what extraction structured.
        """
        return f"item={self.item}; reason={self.reason}; requested_remedy={self.requested_remedy}"


class DecisionObject(BaseModel):
    """Wraps a RefundAssessment with the request-scoped fields the schema
    guardrail and authorization check need. Not a replacement for
    RefundAssessment."""

    tenant_id: str
    order_id: str
    customer_name: str
    ground: RefundGround
    reasoning: str = ""
    evidence_products: list[str] = Field(default_factory=list)
    amount: float


class PolicyChunk(BaseModel):
    """An indexed unit of a merchant's refund policy.

    A chunk missing tenant_id/version/ingested_at is excluded from retrieval
    (fail-closed) — the only way one exists without provenance is a test
    double bypassing ingest_policy_chunk().
    """

    chunk_id: str
    text: str
    tenant_id: Optional[str] = None
    version: Optional[str] = None
    ingested_at: Optional[datetime] = None


class Recommendation(BaseModel):
    """The agent's proposed outcome on the recommend rung (spec 004). Moves no money."""

    ground: RefundGround
    amount: float
    reasoning: str = ""
    evidence_products: list[str] = Field(default_factory=list)


class ReviewerDecision(BaseModel):
    """A human decision on a held entry. At most one per entry (spec 004 FR-013)."""

    kind: Literal["approve", "reject"]
    ground: Optional[RefundGround] = None
    refund_id: Optional[str] = None
    # Internal: shown to reviewers, never returned to the requester.
    reason: Optional[str] = None
    decided_at: datetime


class HoldAndReviewEntry(BaseModel):
    """A record of a request or reply diverted from automatic processing."""

    id: str
    created_at: datetime
    trigger: Literal[
        "input_guardrail",
        "output_guardrail",
        "schema_guardrail",
        "authorization",
        "low_confidence_retrieval",
        "assessment_unusable",
        "recommendation",
        "kill_switch",
    ]
    order_id: Optional[str] = None
    tenant_id: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    # The Idempotency-Key of the request that created the entry, so a
    # same-key retry gets this entry back instead of a fresh evaluation.
    idempotency_key: Optional[str] = None
    # The rung active when the entry was created, by name (spec 006 FR-009):
    # a name keeps its meaning if a rung is later inserted into the ladder.
    # None for entries that predate the ladder.
    rung_name: Optional[str] = None
    recommendation: Optional[Recommendation] = None
    # Kill-switch entries only: the deterministic input screen's verdict.
    suspected_injection: Optional[bool] = None
    decision: Optional[ReviewerDecision] = None

    @property
    def rung(self) -> Optional[int]:
        """The rung's current position in the ladder, as the review API reports it."""
        if self.rung_name is None:
            return None
        # Imported here: app.ladder -> app.rungs -> guardrails -> this module.
        from app.ladder import position

        return position(self.rung_name)


class RetrievalEvalCase(BaseModel):
    """One held-out (query, correct-chunk) pair for the retrieval eval set."""

    tenant_id: str
    query: str
    expected_chunk_id: str
