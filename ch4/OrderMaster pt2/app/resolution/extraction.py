"""Structured-claim extraction: a three-way strategy seam mirroring
app/refund_assessors.py's rule-based/agent/stub shape (research.md §2).
"""

from __future__ import annotations

import json
from typing import Optional, Protocol

from app.models import Order
from app.resolution.models import StructuredClaim

_REASON_KEYWORDS: list[tuple[list[str], str]] = [
    (["damaged", "broken", "defective", "cracked"], "item damaged"),
    (
        ["never arrived", "did not arrive", "didn't arrive", "not received", "never received"],
        "item not received",
    ),
    (["wrong item", "wrong product", "incorrect item"], "wrong item received"),
    (
        ["changed my mind", "don't want", "do not want", "no longer want"],
        "customer changed mind",
    ),
]


class ClaimExtractor(Protocol):
    def __call__(self, order: Order, message: str, caption: Optional[str]) -> StructuredClaim: ...


def _categorize_reason(text: str) -> str:
    lowered = text.lower()
    for keywords, label in _REASON_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            return label
    return "unspecified"


def _categorize_remedy(text: str) -> str:
    lowered = text.lower()
    if "replace" in lowered or "exchange" in lowered:
        return "replacement"
    return "refund"


def _match_item(order: Order, text: str) -> str:
    lowered = text.lower()
    for item in order.items:
        if item.product.lower() in lowered:
            return item.product
    if len(order.items) == 1:
        return order.items[0].product
    return ""


def rule_based_extractor() -> ClaimExtractor:
    """Categorizes the message into fixed labels rather than copying it —
    this is what actually removes any embedded instruction: text that
    doesn't match a known category simply falls into "unspecified"."""

    def extract(order: Order, message: str, caption: Optional[str]) -> StructuredClaim:
        combined = f"{message} {caption or ''}"
        return StructuredClaim(
            item=_match_item(order, combined),
            reason=_categorize_reason(combined),
            requested_remedy=_categorize_remedy(combined),
        )

    return extract


EXTRACTION_PROMPT = """\
Read the customer's cancellation/refund request and the order it concerns.
Extract exactly three fields, reply with JSON only, keys in this order:
  "item"               the product from the order the request concerns, or "" if unclear
  "reason"             a short (few words) category of why, not a copy of their message
  "requested_remedy"   "refund" or "replacement"

ORDER PRODUCTS
{products}

CUSTOMER REQUEST
{message}
{caption_line}
"""

MAX_TOKENS = 200


def agent_extractor(model: Optional[str] = None, timeout_s: Optional[float] = None) -> ClaimExtractor:
    """LLM-backed extraction, reusing the existing vendor-isolated call_model()."""
    from app.refund_assessors import DEFAULT_MODEL, DEFAULT_TIMEOUT_S, _strip_code_fence, call_model

    resolved_model = model or DEFAULT_MODEL
    resolved_timeout = timeout_s if timeout_s is not None else DEFAULT_TIMEOUT_S

    def extract(order: Order, message: str, caption: Optional[str]) -> StructuredClaim:
        prompt = EXTRACTION_PROMPT.format(
            products=", ".join(i.product for i in order.items),
            message=message,
            caption_line=f"CAPTION\n{caption}" if caption else "",
        )
        raw = call_model(prompt, resolved_model, resolved_timeout)
        try:
            payload = json.loads(_strip_code_fence(raw))
            return StructuredClaim(
                item=str(payload.get("item", "")),
                reason=str(payload.get("reason", ""))[:200],
                requested_remedy=str(payload.get("requested_remedy", "refund")),
            )
        except (ValueError, TypeError):
            return StructuredClaim()

    return extract


def stub_extractor(canned: StructuredClaim) -> ClaimExtractor:
    def extract(order: Order, message: str, caption: Optional[str]) -> StructuredClaim:
        return canned

    return extract
