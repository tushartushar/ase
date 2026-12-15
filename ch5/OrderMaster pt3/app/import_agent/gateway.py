"""The model behind one seam (FR-018, research R3).

ScriptedGateway replays fixed turns and drives every test. AnthropicGateway
calls the Messages API with client-side tools. The transcript is append-only:
the provider's own assistant content is replayed unchanged, which current
models need for their thinking blocks.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from app.imports.models import TranscriptEntry

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ModelTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: str = "tool_use"          # tool_use | end_turn | max_tokens | refusal
    provider_content: Any = None


class ModelUnavailable(Exception):
    """The provider could not answer: network, credential, rate limit or server error."""


class ModelGateway(Protocol):
    model: str

    def complete(self, system: str, transcript: list[TranscriptEntry], tools: list[dict]) -> ModelTurn: ...


class ScriptExhausted(AssertionError):
    """A test's script ran out: the run asked for more turns than the test planned."""


class ScriptedGateway:
    model = "scripted"

    def __init__(self, turns: list[ModelTurn], repeat_last: bool = False) -> None:
        self.turns = list(turns)
        self.repeat_last = repeat_last
        self.calls: list[list[TranscriptEntry]] = []

    def complete(self, system, transcript, tools) -> ModelTurn:
        self.calls.append(list(transcript))
        index = len(self.calls) - 1
        if index < len(self.turns):
            return self.turns[index]
        if self.repeat_last and self.turns:
            return self.turns[-1]
        raise ScriptExhausted(f"no scripted turn {index + 1}")


def _block(block) -> dict:
    if hasattr(block, "model_dump"):
        return block.model_dump(mode="json", exclude_none=True)
    return dict(vars(block))


def to_messages(transcript: list[TranscriptEntry]) -> list[dict]:
    messages = []
    for entry in transcript:
        if entry.role == "user":
            messages.append({"role": "user", "content": entry.content})
        elif entry.role == "assistant":
            content = entry.provider_content
            if content is None:
                content = ([{"type": "text", "text": entry.content["text"]}] if entry.content["text"] else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]}
                    for c in entry.content["tool_calls"]]
            messages.append({"role": "assistant", "content": content})
        else:
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": r["id"], "content": json.dumps(r["result"]),
                 "is_error": "error" in r["result"]}
                for r in entry.content]})
    return messages


class AnthropicGateway:
    def __init__(self, client=None, model: str = DEFAULT_MODEL, timeout_s: float = 60.0) -> None:
        self._client = client
        self.model = model
        self.timeout_s = timeout_s

    @property
    def client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(timeout=self.timeout_s, max_retries=0)
        return self._client

    def request(self, system: str, transcript: list[TranscriptEntry], tools: list[dict]) -> dict:
        """The request body. Forced tool choice is refused by current models, so
        it is auto; the beta fields go in extra_body/extra_headers, which every
        SDK version passes through."""
        return dict(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=to_messages(transcript),
            tools=tools,
            tool_choice={"type": "auto"},
            extra_headers={"anthropic-beta": FALLBACK_BETA},
            extra_body={"fallbacks": "default", "output_config": {"effort": "medium"},
                        "cache_control": {"type": "ephemeral"}},
        )

    def complete(self, system, transcript, tools) -> ModelTurn:
        import anthropic

        try:
            message = self.client.messages.create(**self.request(system, transcript, tools))
        except anthropic.APIError as error:
            status = getattr(error, "status_code", None)
            raise ModelUnavailable(type(error).__name__ + (f" ({status})" if status else "")) from error
        text = "".join(b.text for b in message.content if b.type == "text")
        calls = [ToolCall(id=b.id, name=b.name, arguments=dict(b.input)) for b in message.content if b.type == "tool_use"]
        stop = message.stop_reason if message.stop_reason in {"end_turn", "max_tokens", "refusal"} else "tool_use"
        return ModelTurn(text=text, tool_calls=calls, stop=stop, provider_content=[_block(b) for b in message.content])


def turn(*calls: ToolCall, text: str = "", stop: Optional[str] = None) -> ModelTurn:
    """A scripted turn."""
    return ModelTurn(text=text, tool_calls=list(calls), stop=stop or ("tool_use" if calls else "end_turn"))
