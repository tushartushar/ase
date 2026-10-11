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
    ]
    order_id: Optional[str] = None
    tenant_id: Optional[str] = None
    payload: dict = Field(default_factory=dict)
    # The Idempotency-Key of the request that created the entry, so a
    # same-key retry gets this entry back instead of a fresh evaluation.
    idempotency_key: Optional[str] = None


class RetrievalEvalCase(BaseModel):
    """One held-out (query, correct-chunk) pair for the retrieval eval set."""

    tenant_id: str
    query: str
    expected_chunk_id: str
