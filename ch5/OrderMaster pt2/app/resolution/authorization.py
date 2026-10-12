"""Tool-boundary checks for the act step (User Story 3, FR-010).

Both run immediately before the in-process update_status call, independently
re-deriving their own conclusions — neither trusts the schema guardrail or
the decide step. They are two different kinds of check, kept as separate
functions:

- `authorize_refund` is the actual resource-level authorization decision:
  does the requesting tenant own this order?
- `validate_refund_amount` is a business-invariant bounds check, not an
  authorization decision — it's re-verified here as defense in depth (the
  schema guardrail already checks this too), using the same Rejection type
  that guardrail already raises for the identical condition.
"""

from __future__ import annotations

from app.models import Order
from app.refund_policy import Rejection


class AuthorizationError(Exception):
    """Raised when a refund call fails the tool-boundary authorization check."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def authorize_refund(order: Order, tenant_id: str) -> None:
    """Does the requesting tenant actually own this order?"""
    if order.tenant_id != tenant_id:
        raise AuthorizationError("tenant_mismatch")


def validate_refund_amount(order: Order, amount: float) -> None:
    """Is this amount within the order's total? Not an authorization
    decision — a data-invariant check, re-verified independently of
    whatever validated it earlier."""
    if amount > order.total:
        raise Rejection("amount_exceeds_total")
