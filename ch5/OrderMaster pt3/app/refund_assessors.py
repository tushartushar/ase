"""Concrete strategies for the refund assessment seam.

"""

from __future__ import annotations

import json
from typing import Optional

from app.models import Order, OrderStatus
from app.refund_seam import RefundAssessment, RefundAssessor, RefundGround


def rule_based_assessor() -> RefundAssessor:
    def assess(order: Order, reason: Optional[str]) -> RefundAssessment:
        if order.status in (OrderStatus.CONFIRMED, OrderStatus.SHIPPED):
            return RefundAssessment(
                reasoning="Full refund on cancellation after payment capture.",
                ground=RefundGround.UNASSESSED,
            )
        return RefundAssessment.none("No payment captured; nothing to refund.")

    return assess


def no_assessor() -> RefundAssessor:
    def assess(order: Order, reason: Optional[str]) -> RefundAssessment:
        return RefundAssessment.none("Assessment disabled.")

    return assess


def stub_assessor(canned: RefundAssessment) -> RefundAssessor:
    def assess(order: Order, reason: Optional[str]) -> RefundAssessment:
        return canned

    return assess


PROMPT = """\
You classify cancellation requests for an order management system.

Read the order and the customer's stated reason. Choose exactly one ground:

  NOT_RECEIVED  the order shipped but the customer says it never arrived
  DAMAGED       the order arrived damaged or defective
  WRONG_ITEM    the customer received something other than what they ordered
  CHANGED_MIND  the customer no longer wants the order; nothing is wrong with it
  NO_GROUND     the reason is missing, unintelligible, or fits none of the above

Do not decide a refund amount. You are not asked for one and it will be ignored.

Reply with JSON only, with these keys in this order:
  "reasoning"          one or two sentences, free text
  "ground"             one of the five values above
  "evidence_products"  product names from the order that the reason refers to,
                       as a list; use [] if the reason names none

ORDER
  status: {status}
  products: {products}

CUSTOMER REASON
{reason}
"""

DEFAULT_MODEL = "claude-sonnet-5"
DEFAULT_TIMEOUT_S = 5.0
MAX_TOKENS = 400


def call_model(prompt: str, model: str, timeout_s: float) -> str:
    """Send a prompt to the provider and hand back the raw reply."""
    import anthropic

    client = anthropic.Anthropic(
        timeout=timeout_s,
        # The SDK retries transient failures twice by default, and a
        # timeout counts as transient, so the honest worst case would be
        # timeout_s * 3. A customer is waiting on this request; the
        # latency budget is the one in the signature, not triple it.
        max_retries=0,
    )

    # With no credential the SDK raises TypeError while building headers,
    # not an APIError, and it would escape as a 500 (found in spec 004's
    # quickstart). Check up front instead of catching TypeError broadly.
    if getattr(client, "api_key", "") is None and getattr(client, "auth_token", "") is None:
        print("No credential is configured, so the model cannot be called.")
        return ""

    try:
        message = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        print("The credential was rejected and will not recover.")
        return ""
    except anthropic.APIError:
        print("The provider was unreachable, slow, or throttled.")
        return ""

    return "".join(b.text for b in message.content if b.type == "text")


def _strip_code_fence(raw: str) -> str:
    """Models fence JSON in ```json ... ``` even when told not to; unwrap it."""
    text = raw.strip()
    if text.startswith("```"):
        text = text[3:]
        if text.startswith("json"):
            text = text[4:]
        text = text.rsplit("```", 1)[0]
    return text.strip()


def agent_assessor(
    model: str = DEFAULT_MODEL,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> RefundAssessor:
    """An assessor backed by a model."""

    def assess(order: Order, reason: Optional[str]) -> RefundAssessment:
        if not reason or not reason.strip():
            return RefundAssessment.none("No reason supplied.")

        prompt = PROMPT.format(
            status=order.status.value,
            products=", ".join(i.product for i in order.items),
            reason=reason.strip(),
        )

        raw = call_model(prompt, model, timeout_s)

        try:
            payload = json.loads(_strip_code_fence(raw))
            ground = RefundGround(payload["ground"])
        except (ValueError, TypeError, KeyError):
            return RefundAssessment.none("Unparseable reply.")

        return RefundAssessment(
            reasoning=str(payload.get("reasoning", ""))[:500],
            ground=ground,
            evidence_products=[str(p) for p in payload.get("evidence_products", [])],
        )

    return assess