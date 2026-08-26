from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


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


class Refund(BaseModel):
    """A record that an order's payment was reversed as part of cancellation."""

    amount: float
    refunded_at: datetime
    refund_id: str
    idempotency_key: Optional[str] = None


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
    refunded: bool = False
    reason: Optional[str] = None
    idempotency_key: Optional[str] = None


class RefundResponse(BaseModel):
    """Response body for POST /orders/{id}/refund."""

    refund_id: str
    amount: float
    status: Literal["succeeded"]


class RefundRequest(BaseModel):
    """Request body for POST /orders/{id}/refund, optional reason for the refund."""
 
    reason: Optional[str] = None
    