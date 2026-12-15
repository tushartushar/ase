"""The model seam (spec 007 FR-018, research R3). No live model: a fake client
stands in for the provider."""

from types import SimpleNamespace

import anthropic
import httpx
import pytest

from app.import_agent.gateway import (AnthropicGateway, ModelUnavailable, ScriptedGateway, ScriptExhausted, ToolCall,
                                      to_messages, turn)
from app.imports.models import TranscriptEntry


def test_the_scripted_gateway_replays_turns_and_records_calls():
    first, second = turn(ToolCall("1", "profile_sheet", {})), turn(text="done")
    gateway = ScriptedGateway([first, second])
    assert first is gateway.complete("s", [TranscriptEntry(role="user", content="hi")], [])
    assert second is gateway.complete("s", [], [])
    assert [1, 0] == [len(c) for c in gateway.calls]
    with pytest.raises(ScriptExhausted):
        gateway.complete("s", [], [])


def test_a_repeating_script_repeats_its_last_turn():
    only = turn(ToolCall("1", "finish", {}))
    gateway = ScriptedGateway([only], repeat_last=True)
    assert [only, only, only] == [gateway.complete("s", [], []) for _ in range(3)]


def test_scripted_turn_stops():
    assert ("tool_use", "end_turn", "max_tokens") == (
        turn(ToolCall("1", "finish", {})).stop, turn(text="hi").stop, turn(text="hi", stop="max_tokens").stop)


class Block(SimpleNamespace):
    pass


class Dumping(SimpleNamespace):
    def model_dump(self, **_):
        return {"type": self.type, "thinking": self.thinking}


class FakeClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.sent = reply, error, None
        self.messages = self

    def create(self, **request):
        self.sent = request
        if self.error:
            raise self.error
        return self.reply


def reply(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


def test_the_request_uses_auto_tool_choice_fallbacks_effort_and_caching():
    client = FakeClient(reply(Block(type="text", text="ok"), stop="end_turn"))
    gateway = AnthropicGateway(client=client)
    gateway.complete("system", [TranscriptEntry(role="user", content="go")], [{"name": "finish"}])
    sent = client.sent
    assert ("claude-opus-5-5", 16000, "system", {"type": "auto"}) == \
        (sent["model"], sent["max_tokens"], sent["system"], sent["tool_choice"])
    assert {"anthropic-beta": "server-side-fallback-2026-07-01"} == sent["extra_headers"]
    assert {"fallbacks": "default", "output_config": {"effort": "medium"}, "cache_control": {"type": "ephemeral"}} == \
        sent["extra_body"]
    assert [{"role": "user", "content": "go"}] == sent["messages"]


def test_a_reply_becomes_a_turn_and_keeps_the_provider_content():
    thinking = Dumping(type="thinking", thinking="")
    client = FakeClient(reply(thinking, Block(type="text", text="Reading. "),
                              Block(type="tool_use", id="t1", name="read_rows", input={"start": 1, "count": 5})))
    result = AnthropicGateway(client=client).complete("s", [], [])
    assert ("Reading. ", "tool_use") == (result.text, result.stop)
    assert [ToolCall("t1", "read_rows", {"start": 1, "count": 5})] == result.tool_calls
    assert {"type": "thinking", "thinking": ""} == result.provider_content[0]
    assert {"type": "tool_use", "id": "t1", "name": "read_rows", "input": {"start": 1, "count": 5}} == \
        result.provider_content[2]


@pytest.mark.parametrize("stop", ["end_turn", "max_tokens", "refusal"])
def test_stop_reasons_are_kept(stop):
    assert stop == AnthropicGateway(client=FakeClient(reply(stop=stop))).complete("s", [], []).stop


def test_a_provider_error_is_model_unavailable():
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.APIConnectionError(request=request)
    with pytest.raises(ModelUnavailable, match="APIConnectionError"):
        AnthropicGateway(client=FakeClient(error=error)).complete("s", [], [])


def test_the_client_is_built_lazily_with_no_retries(monkeypatch):
    made = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: made.update(kw) or "client")
    gateway = AnthropicGateway(timeout_s=12.0)
    assert made == {}
    assert "client" == gateway.client
    assert {"timeout": 12.0, "max_retries": 0} == made


def test_the_transcript_becomes_append_only_messages():
    transcript = [
        TranscriptEntry(role="user", content="start"),
        TranscriptEntry(role="assistant", content={"text": "x", "tool_calls": []},
                        provider_content=[{"type": "thinking", "thinking": "", "signature": "s"}]),
        TranscriptEntry(role="assistant", content={"text": "", "tool_calls": [
            {"id": "a", "name": "finish", "arguments": {}}]}),
        TranscriptEntry(role="assistant", content={"text": "note", "tool_calls": []}),
        TranscriptEntry(role="tool_results", content=[{"id": "a", "result": {"passed": True}},
                                                      {"id": "b", "result": {"error": "unknown_tool"}}]),
    ]
    messages = to_messages(transcript)
    assert [{"type": "thinking", "thinking": "", "signature": "s"}] == messages[1]["content"]
    assert [{"type": "tool_use", "id": "a", "name": "finish", "input": {}}] == messages[2]["content"]
    assert [{"type": "text", "text": "note"}] == messages[3]["content"]
    assert [{"type": "tool_result", "tool_use_id": "a", "content": '{"passed": true}', "is_error": False},
            {"type": "tool_result", "tool_use_id": "b", "content": '{"error": "unknown_tool"}', "is_error": True}] == \
        messages[4]["content"]
    assert ["user", "assistant", "assistant", "assistant", "user"] == [m["role"] for m in messages]


def test_a_rejected_key_is_named_with_its_status():
    """Found in the real-model run: a bad key must not look like an outage."""
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(401, request=request, json={"type": "error", "error": {"type": "authentication_error"}})
    error = anthropic.AuthenticationError("invalid x-api-key", response=response, body=None)
    with pytest.raises(ModelUnavailable, match=r"^AuthenticationError \(401\)$"):
        AnthropicGateway(client=FakeClient(error=error)).complete("s", [], [])
