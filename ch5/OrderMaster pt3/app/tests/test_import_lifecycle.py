"""The run state machine: one transition function, FR-021's table (spec 007 research R6)."""

import pytest

from app.imports import seed
from app.imports.lifecycle import RUN_TRANSITIONS, TransitionRefused, transition
from app.imports.models import RunStatus as S
from app.tests.import_helpers import make_run, reset_import_stores

ALLOWED = [(a, b) for a, targets in RUN_TRANSITIONS.items() for b in targets]
TERMINAL = [S.PUBLISHED, S.PARTIALLY_PUBLISHED, S.FAILED, S.CANCELLED, S.DISCARDED]


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    yield
    reset_import_stores()


def path_to(target):
    """The shortest chain of allowed transitions from WORKING to `target`."""
    paths = {S.WORKING: []}
    frontier = [S.WORKING]
    while frontier:
        state = frontier.pop(0)
        for nxt in sorted(RUN_TRANSITIONS[state], key=lambda s: s.value):
            if nxt not in paths:
                paths[nxt] = paths[state] + [nxt]
                frontier.append(nxt)
    return paths[target]


def run_in(status):
    """A run brought to `status` through transition() itself."""
    run = make_run(seed.FUZZ_SHEET)
    for step in path_to(status):
        transition(run, step, reason="setup")
    return run


def test_the_table_is_exactly_fr_021():
    assert {
        S.WORKING: {S.AWAITING_ANSWER, S.READY_FOR_REVIEW, S.FAILED, S.CANCELLED},
        S.AWAITING_ANSWER: {S.WORKING, S.CANCELLED},
        S.READY_FOR_REVIEW: {S.PUBLISHING, S.WORKING, S.DISCARDED},
        S.PUBLISHING: {S.PUBLISHED, S.PARTIALLY_PUBLISHED},
    } == {k: v for k, v in RUN_TRANSITIONS.items() if v}
    assert all(not RUN_TRANSITIONS[t] for t in TERMINAL)


@pytest.mark.parametrize("start,to", ALLOWED)
def test_every_allowed_transition_is_applied_and_recorded(start, to):
    run = run_in(start)
    transition(run, to, reason="test")
    assert to == run.status
    assert {"from": start.value, "to": to.value, "reason": "test"} == run.trajectory[-1].data


@pytest.mark.parametrize("start", TERMINAL)
def test_nothing_leaves_a_terminal_state(start):
    run = run_in(start)
    with pytest.raises(TransitionRefused):
        transition(run, S.WORKING)
    assert start == run.status


@pytest.mark.parametrize("start,to", [(S.WORKING, S.PUBLISHING), (S.WORKING, S.PUBLISHED),
                                      (S.AWAITING_ANSWER, S.READY_FOR_REVIEW), (S.READY_FOR_REVIEW, S.FAILED),
                                      (S.PUBLISHING, S.WORKING)])
def test_moves_outside_the_table_are_refused(start, to):
    run = run_in(start)
    with pytest.raises(TransitionRefused, match=f"{start.value} -> {to.value}"):
        transition(run, to)


def test_a_new_run_records_its_first_status():
    run = make_run(seed.FUZZ_SHEET)
    assert {"from": None, "to": "WORKING", "reason": "created"} == run.trajectory[0].data
