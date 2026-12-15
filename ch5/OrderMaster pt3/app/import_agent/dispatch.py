"""Tool schemas and dispatch (FR-011, FR-012, FR-015, research R4).

dispatch() never raises into the loop: an unknown tool, invalid arguments or a
host refusal comes back to the agent as an error result, and every call,
valid or not, is recorded in the trajectory.
"""

from __future__ import annotations

import hashlib
import json

from pydantic import ValidationError

from app.import_agent.gateway import ToolCall
from app.imports.tools import TOOLS, RunContext, ToolError
from app.imports.trajectory import record


def _strict(schema):
    """Every object in the schema refuses unknown properties."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            schema.setdefault("additionalProperties", False)
        for value in schema.values():
            _strict(value)
    elif isinstance(schema, list):
        for value in schema:
            _strict(value)
    return schema


def tool_schemas() -> list[dict]:
    """Sorted by name, so the prefix the provider caches never changes."""
    return [
        {"name": name, "description": description, "input_schema": _strict(model.model_json_schema())}
        for name, (description, model, _) in sorted(TOOLS.items())
    ]


def tool_schema_sha256() -> str:
    return hashlib.sha256(json.dumps(tool_schemas(), sort_keys=True).encode()).hexdigest()


def dispatch(ctx: RunContext, call: ToolCall) -> dict:
    run = ctx.run
    tool = TOOLS.get(call.name)
    if tool is None:
        result = {"error": "unknown_tool", "detail": f"no tool named {call.name!r}"}
        record(run, "tool_call", id=call.id, name=call.name, arguments=call.arguments, valid=False, error="unknown_tool")
    else:
        _, model, fn = tool
        try:
            args = model.model_validate(call.arguments)
        except ValidationError as invalid:
            details = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in invalid.errors()]
            result = {"error": "invalid_arguments", "details": details}
            record(run, "tool_call", id=call.id, name=call.name, arguments=call.arguments, valid=False, error=details)
        else:
            record(run, "tool_call", id=call.id, name=call.name, arguments=args.model_dump(mode="json"), valid=True)
            try:
                result = fn(ctx, args)
            except ToolError as refused:
                result = {"error": "tool_failed", "detail": str(refused)}
            except Exception as unexpected:  # a host bug must not end the run (FR-015)
                result = {"error": "tool_failed", "detail": type(unexpected).__name__}
    record(run, "tool_result", id=call.id, result=result)
    return result
