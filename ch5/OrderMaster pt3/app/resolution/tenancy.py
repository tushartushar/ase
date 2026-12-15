from typing import Optional

import app.store as store
from app.models import Order


class OrderNotVisible(Exception):
    """Raised when an order doesn't exist, or exists but belongs to a
    different tenant than the one making the request.

    Deliberately a single exception for both cases (see research.md §12):
    a caller must not be able to distinguish "doesn't exist" from "exists,
    wrong tenant" — both map to the same 404 at the router.
    """


def extract_tenant_header(raw: Optional[str]) -> str:
    """Normalize the caller-supplied X-Tenant-Id header value.

    Trusted as-is (no authentication) per spec Clarification Q2 — this only
    guards against a missing/blank header, not against a false claim.
    """
    if raw is None or not raw.strip():
        raise ValueError("X-Tenant-Id header is required")
    return raw.strip()


def get_order_for_tenant(order_id: str, tenant_id: str) -> Order:
    """Return the order only if it exists AND belongs to this tenant.

    Raises OrderNotVisible otherwise — the mandatory tenant condition is
    applied at the point of lookup, not filtered afterward (FR-004).
    """
    order = store.orders.get(order_id)
    if order is None or order.tenant_id != tenant_id:
        raise OrderNotVisible(order_id)
    return order


def list_customer_history(tenant_id: str, order: Order) -> list[Order]:
    """Other orders belonging to this tenant, for the same customer, per
    spec Clarification Q4 — no new support-ticket/case entity."""
    return [
        o
        for o in store.orders.values()
        if o.tenant_id == tenant_id
        and o.customer_name == order.customer_name
        and o.id != order.id
    ]
