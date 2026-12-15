from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from pydantic_core import PydanticCustomError

from app import ladder, rungs

router = APIRouter(prefix="/ladder", tags=["ladder"])


class OverrideBody(BaseModel):
    rung: str

    @field_validator("rung", mode="before")
    @classmethod
    def _a_rung_on_the_ladder(cls, value: Any) -> Any:
        """Valid names come from rungs.LADDER, so a new rung needs no edit here
        (spec 006 FR-008). The error is the same literal_error the earlier
        fixed list produced, names listed top rung first (006 FR-001)."""
        names = [p.name for p in reversed(rungs.LADDER)]
        if value not in names:
            expected = ", ".join(repr(n) for n in names[:-1]) + f" or {names[-1]!r}"
            raise PydanticCustomError("literal_error", "Input should be {expected}", {"expected": expected})
        return value


@router.get("")
def get_ladder() -> dict:
    """The active rung, the configured rung, and any override. Governed by api/ladder.openapi.yaml."""
    return ladder.report()


@router.put("/override")
def override_rung(body: OverrideBody) -> dict:
    """Lower the active rung. Upward moves are refused (409); only a
    configuration change and restart can raise it (spec 004 FR-016)."""
    try:
        ladder.set_override_name(body.rung)
    except ladder.UpwardOverrideRefused as refused:
        raise HTTPException(status_code=409, detail=str(refused))
    return ladder.report()
