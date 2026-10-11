
import os

from app.models import Order, OrderStatus
from app.refund_seam import RefundAssessment, RefundAssessor, RefundGround


GROUND_VALUE: dict[RefundGround, float] = {
    RefundGround.NOT_RECEIVED: 1.00,
    RefundGround.DAMAGED:      1.00,
    RefundGround.WRONG_ITEM:   1.00,
    RefundGround.CHANGED_MIND: 0.80,
    RefundGround.UNASSESSED:   1.00,
    RefundGround.NO_GROUND:    0.00,
}

SHIPMENT_GROUNDS = {
    RefundGround.NOT_RECEIVED,
    RefundGround.DAMAGED,
    RefundGround.WRONG_ITEM,
}
 
 
def compute_amount(ground: RefundGround, order: Order) -> float:
    """Price a ground. The only path from a judgment to money."""
    return round(order.total * GROUND_VALUE[ground], 2)
 
 
def ground_is_possible(ground: RefundGround, order: Order) -> bool:
    """Could this ground be true, given what the order actually is?"""
    if ground in SHIPMENT_GROUNDS:
        return order.status == OrderStatus.SHIPPED
    return True
 
 
class Rejection(Exception):
    """The typed reject signal.
 
    Carries the name of the predicate that failed, so the host can branch
    on it and the trace can record which check refused the assessment.
    """
 
    def __init__(self, predicate: str) -> None:
        self.predicate = predicate
        super().__init__(predicate)
 
 
def get_assessor() -> RefundAssessor:
    """The enabling point.

    Unset or "rules" selects the rules, and "agent" the model. Everything
    else, "off" and any unrecognised value included, selects no assessor, so
    every refund request is held for review. A mistyped mode fails closed
    rather than quietly turning into the rules (spec 005, FR-009).
    """
    choice = os.environ.get("ORDERMASTER_ASSESSOR")

    if choice is None or choice == "rules":
        from app.refund_assessors import rule_based_assessor

        return rule_based_assessor()

    if choice == "agent":
        from app.refund_assessors import agent_assessor

        return agent_assessor()

    from app.refund_assessors import no_assessor

    return no_assessor()
 
 
def verify(assessment: RefundAssessment, order: Order) -> None:
    if not assessment.assessed:
        raise Rejection("no_assessment")
 
    on_order = {item.product for item in order.items}
    if any(p not in on_order for p in assessment.evidence_products):
        raise Rejection("evidence_not_on_order")
 
    if not ground_is_possible(assessment.ground, order):
        raise Rejection("ground_impossible_for_status")
    