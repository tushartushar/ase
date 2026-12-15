"""Drives a run from request to its next stop (research R2, R7).

The agent is handed in by the caller (the router reads it from app.state), so
this module never imports app.import_agent (FR-041). The driver, not the
agent, changes a run's status: the agent only reports how it stopped.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterator, Optional, Protocol
from uuid import uuid4

import app.imports.store as store
from app.catalog import service as catalog
from app.imports import exit_check, lifecycle, publisher, rungs, summary
from app.imports.models import ImportRun, ImportSettings, Rung, RunStatus, TranscriptEntry
from app.imports.sheet import read_sheet
from app.imports.tools import RunContext
from app.imports.trajectory import record


@dataclass(frozen=True)
class Stop:
    kind: str                     # "ready" | "awaiting" | "failed"
    reason: Optional[str] = None


READY = Stop("ready")
AWAITING = Stop("awaiting")


def failed(reason: str) -> Stop:
    return Stop("failed", reason)


class RunAgent(Protocol):
    def advance(self, run: ImportRun, ctx: RunContext) -> Stop: ...


class RunNotVisible(Exception):
    """Missing, or another tenant's run (404)."""


class RunBusy(Exception):
    """Another request is driving this run (409, research R7)."""


@contextmanager
def run_lock(run_id: str) -> Iterator[None]:
    lock = store.run_locks.setdefault(run_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise RunBusy(run_id)
    try:
        yield
    finally:
        lock.release()


def settings_for(tenant_id: str) -> ImportSettings:
    return store.settings.get(tenant_id) or ImportSettings(tenant_id=tenant_id)


def get_run(tenant_id: str, run_id: str) -> ImportRun:
    run = store.runs.get(run_id)
    if run is None or run.tenant_id != tenant_id:
        raise RunNotVisible(run_id)
    return run


def context(run: ImportRun) -> RunContext:
    return RunContext(run_id=run.id, tenant_id=run.tenant_id, supplier=run.supplier)


def say(run: ImportRun, text: str, via: str) -> None:
    """Merchant input goes to the agent's transcript and the trajectory."""
    run.transcript.append(TranscriptEntry(role="user", content=text))
    record(run, "merchant_input", via=via, text=text)


def create_run(tenant_id: str, supplier: str, instruction: str, sheet_csv: str, agent: RunAgent) -> ImportRun:
    rung = settings_for(tenant_id).rung
    sheet = read_sheet(sheet_csv)
    if Rung.OFF == rung:
        rungs.check_off_rung(tenant_id, sheet)  # 422 before any run exists (FR-031)
    now = datetime.now(timezone.utc)
    run = ImportRun(id=uuid4().hex, tenant_id=tenant_id, supplier=supplier.strip(), instruction=instruction,
                    sheet=sheet, rung=rung, created_at=now, updated_at=now)
    store.runs[run.id] = run
    lifecycle.start(run)
    with run_lock(run.id):
        record(run, "merchant_input", via="instruction", text=instruction)
        start(run, agent)
    return run


def start(run: ImportRun, agent: RunAgent) -> None:
    """Route a new run by its rung (research R12)."""
    if Rung.OFF == run.rung:
        rungs.set_up_off(run)
        _review_or_fail(run)
        return
    approved = rungs.approved_for(run.tenant_id, run.supplier)
    if run.rung in (Rung.SAVED_MAPPING, Rung.ACT_AND_NOTIFY) and approved and rungs.set_up_saved(run, approved):
        needing = rungs.rows_needing_agent(run)
        if not needing:
            _review_or_fail(run)
            return
        _tell_agent(run, f"The approved mapping for {run.supplier} was applied. Only these rows need you: "
                         f"{', '.join(needing)}. Keep the mapping unless it is wrong for them.")
    else:
        _tell_agent(run, "")
    drive(run, agent)


def _tell_agent(run: ImportRun, note: str) -> None:
    text = (f"Supplier: {run.supplier}. The sheet has {len(run.sheet.rows)} rows.\n"
            f"Merchant's instruction: {run.instruction}")
    run.transcript.append(TranscriptEntry(role="user", content=f"{text}\n{note}".strip()))


def _review_or_fail(run: ImportRun) -> None:
    """A run with no agent either passes the exit check or fails: nothing can fix it."""
    if exit_check.check(run).passed:
        enter_review(run)
    else:
        fail(run, "exit_check_failed")


def drive(run: ImportRun, agent: RunAgent) -> None:
    """Advance a WORKING run and apply how it stopped."""
    stop = agent.advance(run, context(run))
    if stop.kind == "ready":
        enter_review(run)
    elif stop.kind == "awaiting":
        lifecycle.transition(run, RunStatus.AWAITING_ANSWER, reason="question")
    else:
        fail(run, stop.reason)


def enter_review(run: ImportRun) -> None:
    lifecycle.transition(run, RunStatus.READY_FOR_REVIEW, reason="exit check passed")
    run.reviewed_hash = summary.batch_hash(run)
    if rungs.act_and_notify_ready(run):
        # Still through READY_FOR_REVIEW, so only FR-021 transitions are used (FR-034).
        publisher.publish(run, run.reviewed_hash)
        finalize_drafts(run)
        rungs.notify(run)


def fail(run: ImportRun, reason: str) -> None:
    run.failure_reason = reason
    lifecycle.transition(run, RunStatus.FAILED, reason=reason)
    finalize_drafts(run)


def finalize_drafts(run: ImportRun) -> None:
    """A terminal run no longer owns its drafts; the merchant may edit them by hand (FR-027)."""
    catalog.set_locked([p.id for p in catalog.batch(run.id)], False)


# --- Merchant actions on an existing run (US3, US4) ---------------------------------

def _locked_run(tenant_id: str, run_id: str):
    run = get_run(tenant_id, run_id)
    return run, run_lock(run.id)


def publish_run(tenant_id: str, run_id: str, batch_hash: str) -> ImportRun:
    run, lock = _locked_run(tenant_id, run_id)
    with lock:
        if run.status not in (RunStatus.READY_FOR_REVIEW, RunStatus.PUBLISHED, RunStatus.PARTIALLY_PUBLISHED):
            raise lifecycle.TransitionRefused(f"cannot publish a run that is {run.status.value}")
        publisher.publish(run, batch_hash)
        finalize_drafts(run)
    return run


def send_back(tenant_id: str, run_id: str, comment: str, agent: RunAgent) -> ImportRun:
    run, lock = _locked_run(tenant_id, run_id)
    with lock:
        if RunStatus.READY_FOR_REVIEW != run.status:
            raise lifecycle.TransitionRefused(f"cannot send back a run that is {run.status.value}")
        if Rung.OFF == run.rung:
            raise lifecycle.TransitionRefused("the off rung has no agent to send a run back to")
        lifecycle.transition(run, RunStatus.WORKING, reason="sent back")
        run.reviewed_hash = None
        run.comments.append({"at": datetime.now(timezone.utc).isoformat(), "text": comment})
        say(run, f"The merchant sent the batch back: {comment}", via="send_back")
        drive(run, agent)
    return run


def answer(tenant_id: str, run_id: str, text: str, agent: RunAgent) -> ImportRun:
    run, lock = _locked_run(tenant_id, run_id)
    with lock:
        if RunStatus.AWAITING_ANSWER != run.status:
            raise lifecycle.TransitionRefused(f"no question is pending; the run is {run.status.value}")
        lifecycle.transition(run, RunStatus.WORKING, reason="answered")
        run.pending_question = None
        say(run, f"The merchant answered: {text}", via="answer")
        drive(run, agent)
    return run


def discard(tenant_id: str, run_id: str) -> ImportRun:
    run, lock = _locked_run(tenant_id, run_id)
    with lock:
        target = RunStatus.DISCARDED if RunStatus.READY_FOR_REVIEW == run.status else RunStatus.CANCELLED
        lifecycle.transition(run, target, reason="discarded by the merchant")
        catalog.delete_batch(run.id)
    return run
