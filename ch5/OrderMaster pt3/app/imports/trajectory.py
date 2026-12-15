"""Append-only trajectory of a run (FR-036). Every owner records its own kind."""

from datetime import datetime, timezone

from app.imports.models import ImportRun, TrajectoryEntry


def record(run: ImportRun, kind: str, **data) -> None:
    run.trajectory.append(TrajectoryEntry(seq=len(run.trajectory) + 1, at=datetime.now(timezone.utc), kind=kind, data=data))
