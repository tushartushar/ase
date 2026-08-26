from enum import Enum
from typing import Optional, Protocol

from pydantic import BaseModel, Field

from app.models import Order


class RefundGround(str, Enum):
    NOT_RECEIVED = "NOT_RECEIVED"
    DAMAGED      = "DAMAGED"
    WRONG_ITEM   = "WRONG_ITEM"
    CHANGED_MIND = "CHANGED_MIND"
    UNASSESSED   = "UNASSESSED"
    NO_GROUND    = "NO_GROUND"


class RefundAssessment(BaseModel):
    """What an assessor returns. A value, never an action."""
 
    reasoning: str = ""
    ground: RefundGround
    evidence_products: list[str] = Field(default_factory=list)
    assessed: bool = True
 
    @classmethod
    def none(cls, why: str = "") -> "RefundAssessment":
        return cls(reasoning=why, ground=RefundGround.NO_GROUND, assessed=False)


class RefundAssessor(Protocol):
    def __call__(self, order: Order, reason: Optional[str]) -> RefundAssessment: 
        ...

