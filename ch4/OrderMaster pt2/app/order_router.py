from datetime import datetime, timezone
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException

import app.store as store
from app.models import (
    CreateOrderRequest,
    Order,
    OrderStatus,
    Refund,
    RefundRequest,
    RefundResponse,
    UpdateStatusRequest,
    VALID_TRANSITIONS,
)
from app.refund_policy import Rejection, compute_amount, get_assessor, verify
from app.refund_seam import RefundAssessor

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("", response_model=Order, status_code=201)
def create_order(body: CreateOrderRequest) -> Order:
    """Create a new order in PENDING status."""
    now = datetime.now(timezone.utc)
    order = Order(
        id=str(uuid4()),
        customer_name=body.customer_name,
        items=body.items,
        status=OrderStatus.PENDING,
        created_at=now,
        updated_at=now,
        tenant_id=body.tenant_id,
    )
    store.orders[order.id] = order
    print(f"Order created: {order.id}")
    return order


@router.get("", response_model=list[Order])
def list_orders(status: Optional[OrderStatus] = None) -> list[Order]:
    """Return all orders, optionally filtered by status."""
    all_orders = list(store.orders.values())
    if status is not None:
        all_orders = [o for o in all_orders if o.status == status]
    return all_orders


@router.get("/{order_id}", response_model=Optional[Order])
def get_order(order_id: str) -> None:
    """Return a single order by ID, or 404 if not found."""
    order = store.orders.get(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.patch("/{order_id}/status", response_model=Order)
def update_status(order_id: str, body: UpdateStatusRequest, assess: RefundAssessor = Depends(get_assessor),) -> Order:
    """Advance or cancel an order according to the state machine.

    Returns 404 if the order does not exist.
    Returns 422 if the requested transition is not allowed from the current state.
    """
    order = store.orders.get(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    allowed = VALID_TRANSITIONS[order.status]
    if body.status not in allowed:
        allowed_names = [s.value for s in allowed] if allowed else []
        raise HTTPException(
            status_code=422,
            detail=(
                f"Cannot transition from {order.status.value} to {body.status.value}. "
                f"Allowed next states: {allowed_names or ['none — terminal state']}"
            ),
        )

    now = datetime.now(timezone.utc)
    update: dict = {"status": body.status, "updated_at": now}

    if body.status == OrderStatus.CANCELLED:
        if body.refunded and order.status in (OrderStatus.CONFIRMED, OrderStatus.SHIPPED):
            assessment = assess(order, body.reason)
            try:
                verify(assessment, order)                       
            except Rejection:                                    
                from app.refund_assessors import rule_based_assessor
                assessment = rule_based_assessor()(order, body.reason)
            amount = compute_amount(assessment.ground, order) 
            update["refund"] = Refund(
                amount=amount,
                refunded_at=now,
                refund_id=str(uuid4()),
                idempotency_key=body.idempotency_key,
            )
        elif body.refunded and order.status == OrderStatus.PENDING:
            raise HTTPException(
                status_code=422,
                detail="Cannot refund a PENDING order — no payment has been captured yet.",
            )
        elif not body.refunded and order.status in (OrderStatus.CONFIRMED, OrderStatus.SHIPPED):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Cannot cancel a {order.status.value} order without a refund. "
                    "Set refunded: true to cancel with a refund."
                ),
            )

    updated = order.model_copy(update=update)
    store.orders[order_id] = updated
    return updated


@router.post("/{order_id}/refund", response_model=RefundResponse)
def refund_order(
    order_id: str,
    idempotency_key: UUID = Header(..., alias="Idempotency-Key"),
    body: Optional[RefundRequest] = None,
    assess: RefundAssessor = Depends(get_assessor),
) -> RefundResponse:
    key = str(idempotency_key)
    order = store.orders.get(order_id)
 
    if order and order.refund and order.refund.idempotency_key == key:
        return RefundResponse(
            refund_id=order.refund.refund_id,
            amount=order.refund.amount,
            status="succeeded",
        )
 
    updated = update_status(
        order_id,
        UpdateStatusRequest(
            status=OrderStatus.CANCELLED,
            refunded=True,
            reason=body.reason if body else None,
            idempotency_key=key,
        ),
        assess=assess,
    )
    if updated.refund is None:                                  # pragma: no cover
        raise HTTPException(status_code=500, detail="Refund was not recorded.")
    return RefundResponse(
        refund_id=updated.refund.refund_id,
        amount=updated.refund.amount,
        status="succeeded",
    )


@router.delete("/{order_id}", status_code=204)
def delete_order(order_id: str) -> None:
    """Permanently remove an order. Returns 404 if not found."""
    if order_id not in store.orders:
        raise HTTPException(status_code=404, detail="Order not found")
    del store.orders[order_id]
