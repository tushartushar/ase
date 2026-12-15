"""The hand-written agent loop (FR-015 to FR-018, research R3, R7).

advance() runs model turns until the run should stop, and reports how it
stopped. It never changes the run's status; the host's driver does.
"""

from __future__ import annotations

import hashlib
import time
from typing import Callable

from app.import_agent.dispatch import dispatch, tool_schema_sha256, tool_schemas
from app.import_agent.gateway import ModelGateway, ModelUnavailable
from app.import_agent.prompt import PROMPT_VERSION, SYSTEM_PROMPT
from app.imports.driver import AWAITING, READY, RunAgent, Stop, failed
from app.imports.models import AgentRelease, ImportRun, TranscriptEntry
from app.imports.tools import WRITE_TOOLS, RunContext
from app.imports.trajectory import record

NUDGE = "Use the tools to continue. Call finish when every row is accounted for."


def release(gateway: ModelGateway) -> AgentRelease:
    sha = tool_schema_sha256()
    key = f"{gateway.model}|{PROMPT_VERSION}|{sha}"
    return AgentRelease(release_id=hashlib.sha256(key.encode()).hexdigest()[:12], model=gateway.model,
                        prompt_version=PROMPT_VERSION, tool_schema_sha256=sha)


class ImportAgent(RunAgent):
    def __init__(self, gateway: ModelGateway, clock: Callable[[], float] = time.monotonic,
                 turn_budget: int = 40, time_budget_s: float = 180.0) -> None:
        self.gateway = gateway
        self.clock = clock
        self.turn_budget = turn_budget
        self.time_budget_s = time_budget_s

    def advance(self, run: ImportRun, ctx: RunContext) -> Stop:
        if run.agent_release is None:
            run.agent_release = release(self.gateway)
        started = self.clock()
        tools = tool_schemas()
        while True:
            if run.turns_used >= self.turn_budget:
                return failed("turn_budget")
            if self.clock() - started > self.time_budget_s:
                return failed("time_budget")
            try:
                reply = self.gateway.complete(SYSTEM_PROMPT, run.transcript, tools)
            except ModelUnavailable as unavailable:
                # Name the provider's error, so a bad key is not mistaken for an outage.
                return failed(f"model_error: {unavailable}")
            run.turns_used += 1
            record(run, "model_turn", text=reply.text, stop=reply.stop,
                   tool_calls=[{"id": c.id, "name": c.name} for c in reply.tool_calls])
            if reply.stop == "refusal":
                return failed("refusal")
            run.transcript.append(TranscriptEntry(
                role="assistant", provider_content=reply.provider_content,
                content={"text": reply.text, "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments} for c in reply.tool_calls]}))
            if not reply.tool_calls:
                # A reply with no tool call does not end the run (FR-016).
                run.transcript.append(TranscriptEntry(role="user", content=NUDGE))
                continue

            results, finished = [], False
            for call in reply.tool_calls:
                result = dispatch(ctx, call)
                results.append({"id": call.id, "result": result})
                if call.name == "finish":
                    finished = result.get("passed") is True
                elif call.name in WRITE_TOOLS:
                    finished = False
            run.transcript.append(TranscriptEntry(role="tool_results", content=results))
            if run.pending_question:
                return AWAITING
            if finished:
                return READY
