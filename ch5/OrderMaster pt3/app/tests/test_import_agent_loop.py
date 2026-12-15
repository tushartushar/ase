"""The hand-written loop (spec 007 FR-015 to FR-018, FR-037, research R3, R7)."""

import pytest

from app.import_agent.gateway import ModelTurn, ModelUnavailable, ScriptedGateway, turn
from app.import_agent.import_agent import NUDGE, ImportAgent, release
from app.imports import seed
from app.imports.driver import AWAITING, READY, failed
from app.imports.models import Merge, Override
from app.imports.sandbox import rebuild
from app.tests.import_helpers import (MESSY_MAPPING, MESSY_RULE, call, ctx_of, make_run, messy_script,
                                      reset_import_stores, ridge_shell_id)


@pytest.fixture(autouse=True)
def clean():
    reset_import_stores()
    seed.seed_demo()
    yield
    reset_import_stores()


def advance(run, *turns, **options):
    gateway = ScriptedGateway(list(turns))
    return ImportAgent(gateway, **options).advance(run, ctx_of(run)), gateway


def test_the_messy_script_ends_ready_after_four_turns():
    run = make_run(seed.MESSY_SHEET)
    stop, gateway = advance(run, *messy_script())
    assert (READY, 4, 4) == (stop, run.turns_used, len(gateway.calls))


def test_a_reply_without_a_tool_call_does_not_end_the_run():
    """FR-016."""
    run = make_run(seed.MESSY_SHEET)
    stop, _ = advance(run, turn(text="I think I'm done."), turn(text="Really.", stop="max_tokens"), *messy_script())
    assert READY == stop
    nudges = [e for e in run.transcript if e.role == "user" and e.content == NUDGE]
    assert 2 == len(nudges)


def finish_result(run):
    results = [e for e in run.transcript if e.role == "tool_results"]
    return next(r["result"] for e in reversed(results) for r in e.content if "passed" in r["result"])


def test_a_refused_finish_returns_the_problems_and_the_run_keeps_working():
    """FR-020: the agent receives the list of problems, and only the host can move the run on."""
    run = make_run(seed.MESSY_SHEET)
    stop, _ = advance(run, turn(call("set_mapping", **MESSY_MAPPING), call("set_pricing", **MESSY_RULE)),
                      turn(call("finish")), turn(call("ask_merchant", question="Merge LK-100?")))
    result = finish_result(run)
    assert False is result["passed"]
    assert [{"code": "draft_invalid", "row_ids": ["r23"], "detail": ""}] == result["problems"]
    assert AWAITING == stop


def test_finish_with_three_unaccounted_rows_names_them():
    """Quickstart A2: finish refused with unaccounted rows."""
    run = make_run(seed.MESSY_SHEET, mapping=MESSY_MAPPING, rule=MESSY_RULE)
    run.merges.append(Merge(row_ids=["r23", "r24"], product_id=ridge_shell_id(), kind="cost_refresh"))
    for row_id in ("r21", "r22", "r19"):
        run.overrides.append(Override(row_id=row_id, field="cost", value="?", reason="test"))
    rebuild(run)
    stop, _ = advance(run, turn(call("finish")), turn(call("ask_merchant", question="Costs for r19, r21, r22?")))
    assert {"code": "unaccounted_rows", "row_ids": ["r19", "r21", "r22"],
            "detail": "draft, merge or mark each of these rows as an exception"} in finish_result(run)["problems"]
    assert (AWAITING, "WORKING") == (stop, run.status.value)


def test_a_write_after_a_passing_finish_in_the_same_turn_keeps_working():
    run = make_run(seed.MESSY_SHEET)
    script = messy_script()
    final = turn(call("finish"), call("override_row", row_id="r22", field="title", value="Cap", reason="x"))
    stop, _ = advance(run, *script[:3], final, turn(call("finish")))
    assert (READY, 5) == (stop, run.turns_used)


def test_ask_merchant_stops_the_loop_awaiting():
    run = make_run(seed.MESSY_SHEET)
    stop, _ = advance(run, turn(call("ask_merchant", question="Is Whsl per pack?")))
    assert AWAITING == stop
    assert "tool_results" == run.transcript[-1].role


def test_the_turn_budget_fails_the_run():
    """FR-017, quickstart A12."""
    run = make_run(seed.MESSY_SHEET)
    stop, _ = advance(run, turn(call("profile_sheet")), turn(call("profile_sheet")), turn_budget=2)
    assert (failed("turn_budget"), 2) == (stop, run.turns_used)


def test_the_time_budget_fails_the_run():
    """Research R7: a fake clock, 100 s per turn against a 180 s budget."""
    run = make_run(seed.MESSY_SHEET)
    ticks = iter(range(0, 10_000, 100))
    stop, gateway = advance(run, *[turn(call("profile_sheet"))] * 5, clock=lambda: next(ticks))
    assert (failed("time_budget"), 1) == (stop, len(gateway.calls))


def test_a_refusal_and_an_unavailable_model_fail_the_run():
    run = make_run(seed.MESSY_SHEET)
    assert failed("refusal") == advance(run, ModelTurn(stop="refusal"))[0]

    class Down:
        model = "down"

        def complete(self, *_):
            raise ModelUnavailable("APIConnectionError")

    run = make_run(seed.MESSY_SHEET)
    assert failed("model_error: APIConnectionError") == ImportAgent(Down()).advance(run, ctx_of(run))


def test_the_transcript_only_grows_across_two_advances():
    run = make_run(seed.MESSY_SHEET)
    advance(run, turn(call("ask_merchant", question="Per pack?")))
    before = [e.model_dump() for e in run.transcript]
    run.pending_question = None
    advance(run, *messy_script())
    assert before == [e.model_dump() for e in run.transcript[:len(before)]]


def test_the_agent_release_is_set_once_and_is_stable():
    run = make_run(seed.MESSY_SHEET)
    advance(run, turn(call("ask_merchant", question="?")))
    first = run.agent_release
    run.pending_question = None
    advance(run, turn(call("ask_merchant", question="?")))
    assert first is run.agent_release
    assert ("scripted", "import-v1") == (first.model, first.prompt_version)
    assert first == release(ScriptedGateway([]))
