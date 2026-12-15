"""The import-run state machine (FR-021, research R6).

transition() is the only code that changes a run's status, as update_status
is for orders. Every transition is recorded in the run's trajectory.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.imports.models import ImportRun, RunStatus as S
from app.imports.trajectory import record

RUN_TRANSITIONS: dict[S, set[S]] = {
    S.WORKING: {S.AWAITING_ANSWER, S.READY_FOR_REVIEW, S.FAILED, S.CANCELLED},
    S.AWAITING_ANSWER: {S.WORKING, S.CANCELLED},
    S.READY_FOR_REVIEW: {S.PUBLISHING, S.WORKING, S.DISCARDED},
    S.PUBLISHING: {S.PUBLISHED, S.PARTIALLY_PUBLISHED},
    S.PUBLISHED: set(),
    S.PARTIALLY_PUBLISHED: set(),
    S.FAILED: set(),
    S.CANCELLED: set(),
    S.DISCARDED: set(),
}


class TransitionRefused(Exception):
    """The move is not in RUN_TRANSITIONS; the routers answer 409 (FR-022)."""


def start(run: ImportRun) -> None:
    """Record the run's first status, set at creation."""
    record(run, "transition", **{"from": None, "to": run.status.value, "reason": "created"})


def transition(run: ImportRun, to: S, reason: Optional[str] = None) -> None:
    if to not in RUN_TRANSITIONS[run.status]:
        raise TransitionRefused(f"{run.status.value} -> {to.value} is not allowed")
    previous = run.status
    run.status = to
    run.updated_at = datetime.now(timezone.utc)
    record(run, "transition", **{"from": previous.value, "to": to.value, "reason": reason})
