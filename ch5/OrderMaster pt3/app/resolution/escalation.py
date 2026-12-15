from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import uuid4

import app.resolution.store as store
from app.resolution.models import HoldAndReviewEntry, Recommendation

Trigger = Literal[
    "input_guardrail",
    "output_guardrail",
    "schema_guardrail",
    "authorization",
    "low_confidence_retrieval",
    "assessment_unusable",
    "recommendation",
    "kill_switch",
]


def escalate(
    trigger: Trigger,
    payload: dict,
    order_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    rung_name: Optional[str] = None,
    recommendation: Optional[Recommendation] = None,
    suspected_injection: Optional[bool] = None,
) -> HoldAndReviewEntry:
    """The single hold-and-review destination every trigger routes into (FR-014)."""
    entry = HoldAndReviewEntry(
        id=str(uuid4()),
        created_at=datetime.now(timezone.utc),
        trigger=trigger,
        order_id=order_id,
        tenant_id=tenant_id,
        payload=payload,
        idempotency_key=idempotency_key,
        rung_name=rung_name,
        recommendation=recommendation,
        suspected_injection=suspected_injection,
    )
    store.hold_and_review.append(entry)
    return entry
