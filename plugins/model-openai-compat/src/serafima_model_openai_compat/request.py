from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk import validate_complete_input


@dataclass(frozen=True)
class WireRequest:
    body: JsonObject
    payload: bytes
    sha256: str


def build_request(
    payload: JsonObject, *, model_alias: str, max_request_bytes: int
) -> WireRequest:
    validated = validate_complete_input(payload, "input")
    messages = cast("list[JsonObject]", validated["messages"])
    tools = cast("list[JsonObject]", validated["tools"])
    body: JsonObject = {
        "model": model_alias,
        "messages": [_wire_message(message) for message in messages],
        "stream": True,
        "max_tokens": validated["max_output_tokens"],
    }
    if tools:
        body["tools"] = [_wire_tool(spec) for spec in tools]
    data = canonical_json(body).encode("utf-8")
    if len(data) > max_request_bytes:
        raise ServiceError(
            "model_request_too_large",
            "размер запроса превышает локальный лимит",
            {"measured_bytes": len(data), "limit": max_request_bytes},
        )
    return WireRequest(body=body, payload=data, sha256=hashlib.sha256(data).hexdigest())


def _wire_message(message: JsonObject) -> JsonObject:
    role = cast(str, message["role"])
    if role in ("system", "user"):
        return {"role": role, "content": message["content"]}
    if role == "assistant":
        wire: JsonObject = {"role": "assistant", "content": message["content"]}
        calls = cast("list[JsonObject]", message["tool_calls"])
        if calls:
            wire["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": canonical_json(call["arguments"]),
                    },
                }
                for call in calls
            ]
        return wire
    return {
        "role": "tool",
        "tool_call_id": message["tool_call_id"],
        "content": message["content"],
    }


def _wire_tool(spec: JsonObject) -> JsonObject:
    return {
        "type": "function",
        "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["input_schema"],
        },
    }
