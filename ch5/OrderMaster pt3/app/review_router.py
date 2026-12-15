from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import app.resolution.tenancy as tenancy
from app.models import RefundGround
from app.resolution.service import REJECT_ONLY, EntryNotVisible, approve_entry, list_entries, reject_entry

router = APIRouter(prefix="/review-entries", tags=["review"])


class ApproveBody(BaseModel):
    ground: Optional[RefundGround] = None


class RejectBody(BaseModel):
    reason: str = Field(min_length=1)


def _tenant(raw: str) -> str:
    try:
        return tenancy.extract_tenant_header(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")


@router.get("")
def list_review_entries(x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> list[dict]:
    """Undecided held entries of the caller's tenant. Governed by api/review.openapi.yaml."""
    return [
        {
            "review_id": e.id,
            "created_at": e.created_at.isoformat(),
            "order_id": e.order_id,
            "tenant_id": e.tenant_id,
            "trigger": e.trigger,
            "rung": e.rung,
            "approvable": e.trigger not in REJECT_ONLY,
            "payload": e.payload,
            "suspected_injection": e.suspected_injection,
            "recommendation": None if e.recommendation is None else e.recommendation.model_dump(mode="json"),
        }
        for e in list_entries(_tenant(x_tenant_id))
    ]


@router.post("/{entry_id}/approve")
def approve_review_entry(
    entry_id: str,
    body: Optional[ApproveBody] = None,
    x_tenant_id: str = Header(..., alias="X-Tenant-Id"),
) -> dict:
    tenant_id = _tenant(x_tenant_id)
    try:
        outcome = approve_entry(entry_id, tenant_id, body.ground if body else None)
    except EntryNotVisible:
        raise HTTPException(status_code=404, detail="Review entry not found")
    return {
        "status": "refunded",
        "review_id": outcome.review_id,
        "refund_id": outcome.refund_id,
        "amount": outcome.amount,
        "ground": outcome.ground.value,
    }


@router.post("/{entry_id}/reject")
def reject_review_entry(
    entry_id: str,
    body: RejectBody,
    x_tenant_id: str = Header(..., alias="X-Tenant-Id"),
) -> dict:
    tenant_id = _tenant(x_tenant_id)
    try:
        outcome = reject_entry(entry_id, tenant_id, body.reason)
    except EntryNotVisible:
        raise HTTPException(status_code=404, detail="Review entry not found")
    return {"status": "rejected", "review_id": outcome.review_id}
