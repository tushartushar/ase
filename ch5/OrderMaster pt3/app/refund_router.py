from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Response

import app.resolution.tenancy as tenancy
from app.models import RefundRequestBody
from app.resolution.service import process_refund_request

router = APIRouter(prefix="/orders", tags=["refunds"])


@router.post("/{order_id}/refund-requests")
def submit_refund_request(
    order_id: str,
    response: Response,
    body: Optional[RefundRequestBody] = None,
    x_tenant_id: str = Header(..., alias="X-Tenant-Id"),
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
) -> dict:
    """The only way to obtain a refund. Governed by api/refund-requests.openapi.yaml."""
    try:
        tenant_id = tenancy.extract_tenant_header(x_tenant_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")

    try:
        outcome = process_refund_request(
            order_id,
            tenant_id,
            message=body.message if body else None,
            caption=body.caption if body else None,
            idempotency_key=str(idempotency_key) if idempotency_key else None,
        )
    except tenancy.OrderNotVisible:
        raise HTTPException(status_code=404, detail="Order not found")

    if outcome.kind == "held":
        response.status_code = 202
        return {"status": "held", "review_id": outcome.review_id, "trigger": outcome.trigger}

    if outcome.kind == "rejected":
        # A reviewer rejected the request this key belongs to. Not a success,
        # not pending; the reviewer's reason stays internal (004 FR-013a).
        response.status_code = 409
        return {"status": "rejected", "review_id": outcome.review_id}

    return {
        "status": "refunded",
        "refund_id": outcome.refund_id,
        "amount": outcome.amount,
        "ground": outcome.ground.value,
        "reply": outcome.reply,
    }
