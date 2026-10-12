import threading
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

import app.store as store
from app.models import (
    CreateOrderRequest,
    Order,
    OrderStatus,
    Refund,
    RefundGrant,
    UpdateStatusRequest,
    VALID_TRANSITIONS,
)
router = APIRouter(prefix="/orders", tags=["orders"])

PAID_STATUSES = (OrderStatus.CONFIRMED, OrderStatus.SHIPPED)

# Serialises update_status's read-check-write. FastAPI runs sync endpoints
# in a thread pool, so without it two requests can interleave.
_transition_lock = threading.Lock()

# Below one cent the 0.80 change-of-mind price can round to a 0.00 refund
# (research R7), so such orders are not refundable at all.
MIN_REFUNDABLE_TOTAL = 0.01

PENDING_REFUND_DETAIL = "Cannot refund a PENDING order — no payment has been captured yet."
BELOW_MIN_TOTAL_DETAIL = "Cannot refund an order whose total is below 0.01."
GRANT_ONLY_ON_PAID_CANCEL_DETAIL = "A refund grant applies only to cancelling a CONFIRMED or SHIPPED order."
REFUND_ENDPOINT_DETAIL = (
    "Refunds are issued only through POST /orders/{id}/refund-requests. "
    "A CONFIRMED or SHIPPED order is cancelled by requesting its refund there."
)


def _transition_detail(order: Order, target: OrderStatus) -> str:
    allowed = VALID_TRANSITIONS[order.status]
    allowed_names = [s.value for s in allowed] if allowed else []
    return (
        f"Cannot transition from {order.status.value} to {target.value}. "
        f"Allowed next states: {allowed_names or ['none — terminal state']}"
    )


def refund_ineligibility_detail(order: Order) -> Optional[str]:
    """Why this order cannot be refunded, or None if it can.

    Reads the order and writes nothing, so the refund pipeline can refuse
    before consulting any assessor (research R7)."""
    if order.status == OrderStatus.PENDING:
        return PENDING_REFUND_DETAIL
    if order.status not in PAID_STATUSES:
        return _transition_detail(order, OrderStatus.CANCELLED)
    if order.total < MIN_REFUNDABLE_TOTAL:
        return BELOW_MIN_TOTAL_DETAIL
    return None


def no_refund_grant() -> None:
    """HTTP callers can never supply a grant; only the refund pipeline,
    calling update_status directly, can (research R1)."""
    return None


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
def update_status(
    order_id: str,
    body: UpdateStatusRequest,
    grant: Optional[RefundGrant] = Depends(no_refund_grant),
) -> Order:
    """Advance or cancel an order according to the state machine.

    Returns 404 if the order does not exist.
    Returns 422 if the requested transition is not allowed from the current
    state, if the request carries `refunded: true`, or if it would cancel a
    paid order without a refund. Refunds come only from the refund pipeline,
    which passes an already-decided `grant` (internal callers only) for a
    CONFIRMED/SHIPPED -> CANCELLED transition.
    """
    # A direct caller that omits `grant` receives the Depends(...) marker,
    # not None; only a real RefundGrant counts.
    if not isinstance(grant, RefundGrant):
        grant = None

    # Read, check and write as one step, so two concurrent requests cannot
    # both pass the state check against the same old order (research R6).
    with _transition_lock:
        order = store.orders.get(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if body.refunded:
            raise HTTPException(status_code=422, detail=REFUND_ENDPOINT_DETAIL)

        if body.status not in VALID_TRANSITIONS[order.status]:
            raise HTTPException(status_code=422, detail=_transition_detail(order, body.status))

        now = datetime.now(timezone.utc)
        update: dict = {"status": body.status, "updated_at": now}

        if grant is not None:
            if body.status != OrderStatus.CANCELLED or order.status not in PAID_STATUSES:
                raise HTTPException(status_code=422, detail=GRANT_ONLY_ON_PAID_CANCEL_DETAIL)
            update["refund"] = Refund(
                amount=grant.amount,
                ground=grant.ground,
                reply=grant.reply,
                refunded_at=now,
                refund_id=str(uuid4()),
                idempotency_key=grant.idempotency_key,
            )
        elif body.status == OrderStatus.CANCELLED and order.status in PAID_STATUSES:
            raise HTTPException(status_code=422, detail=REFUND_ENDPOINT_DETAIL)

        updated = order.model_copy(update=update)
        store.orders[order_id] = updated
        return updated


@router.delete("/{order_id}", status_code=204)
def delete_order(order_id: str) -> None:
    """Permanently remove an order. Returns 404 if not found."""
    if order_id not in store.orders:
        raise HTTPException(status_code=404, detail="Order not found")
    del store.orders[order_id]
