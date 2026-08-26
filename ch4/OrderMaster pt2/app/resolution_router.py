from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, Field

import app.resolution.tenancy as tenancy
from app.resolution.service import resolve

router = APIRouter(prefix="/orders", tags=["resolution"])


class ResolutionRequest(BaseModel):
    """Request body for POST /orders/{id}/resolution-requests."""

    message: str = Field(min_length=1)
    caption: Optional[str] = None


@router.post("/{order_id}/resolution-requests")
def submit_resolution_request(
    order_id: str,
    body: ResolutionRequest,
    response: Response,
    x_tenant_id: str = Header(..., alias="X-Tenant-Id"),
) -> dict:
    try:
        tenant_id = tenancy.extract_tenant_header(x_tenant_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")

    try:
        result = resolve(order_id, tenant_id, body.message, body.caption)
    except tenancy.OrderNotVisible:
        raise HTTPException(status_code=404, detail="Order not found")

    escalated = "escalated" in result.status
    if escalated:
        response.status_code = 202
        return {
            "status": "escalated",
            "escalation_id": result.escalation_id,
            "trigger": result.trigger,
        }

    return {
        "status": "resolved",
        "reply": result.reply,
        "refund": {"refund_id": result.refund_id, "amount": result.amount},
    }
