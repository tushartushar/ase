from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class OrderStatus(str, Enum):
    """Lifecycle states an order can occupy."""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


# Which statuses a given status can transition to
VALID_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.SHIPPED, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: {OrderStatus.DELIVERED, OrderStatus.CANCELLED},
    OrderStatus.DELIVERED: set(),
    OrderStatus.CANCELLED: set(),
}


class OrderItem(BaseModel):
    """A single line item within an order."""

    product: str
    quantity: int = Field(ge=1)
    unit_price: float = Field(ge=0)


class RefundGround(str, Enum):
    """Why a refund is owed. Lives here, not in refund_seam, so Refund can
    store it without a circular import; refund_seam re-exports it."""

    NOT_RECEIVED = "NOT_RECEIVED"
    DAMAGED      = "DAMAGED"
    WRONG_ITEM   = "WRONG_ITEM"
    CHANGED_MIND = "CHANGED_MIND"
    UNASSESSED   = "UNASSESSED"
    NO_GROUND    = "NO_GROUND"


class Refund(BaseModel):
    """A record that an order's payment was reversed as part of cancellation."""

    amount: float
    refunded_at: datetime
    refund_id: str
    idempotency_key: Optional[str] = None
    ground: RefundGround
    reply: str


class RefundGrant(BaseModel):
    """A refund already decided by the refund pipeline, handed to
    update_status to record. Never accepted over HTTP."""

    amount: float = Field(gt=0)
    ground: RefundGround
    reply: str
    idempotency_key: Optional[str] = None

    @field_validator("ground")
    @classmethod
    def _a_grant_needs_a_ground(cls, ground: RefundGround) -> RefundGround:
        if ground == RefundGround.NO_GROUND:
            raise ValueError("a refund grant cannot have ground NO_GROUND")
        return ground


class Order(BaseModel):
    """A customer order and its current lifecycle state."""

    id: str
    customer_name: str
    items: list[OrderItem]
    status: OrderStatus
    created_at: datetime
    updated_at: datetime
    refund: Optional[Refund] = None
    tenant_id: str = "default"

    @property
    def total(self) -> float:
        """Sum of quantity × unit_price across all line items."""
        return sum(i.quantity * i.unit_price for i in self.items)


class CreateOrderRequest(BaseModel):
    """Request body for POST /orders."""

    customer_name: str
    items: list[OrderItem] = Field(min_length=1)
    tenant_id: str = "default"


class UpdateStatusRequest(BaseModel):
    """Request body for PATCH /orders/{id}/status."""

    status: OrderStatus
    # Kept only so it can be refused: `refunded: true` returns 422 pointing at
    # POST /orders/{id}/refund-requests. Dropping the field would make pydantic
    # ignore it, and a caller asking for a refund would silently get a plain
    # cancellation (spec 005, FR-004).
    refunded: bool = False


class RefundRequestBody(BaseModel):
    """Optional request body for POST /orders/{id}/refund-requests."""

    message: Optional[str] = Field(default=None, min_length=1)
    caption: Optional[str] = None
