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
    payload: JsonObject,
    *,
    model_alias: str,
    max_request_bytes: int,
    reasoning_echo: bool = True,
    reasoning_wire_field: str = "reasoning_content",
    include_stream_usage: bool = False,
    temperature: float | None = None,
    stream: bool = True,
) -> WireRequest:
    validated = validate_complete_input(payload, "input")
    messages = cast("list[JsonObject]", validated["messages"])
    tools = cast("list[JsonObject]", validated["tools"])
    body: JsonObject = {
        "model": model_alias,
        "messages": [
            _wire_message(
                message,
                reasoning_echo=reasoning_echo,
                reasoning_wire_field=reasoning_wire_field,
            )
            for message in messages
        ],
        "stream": stream,
        "max_tokens": validated["max_output_tokens"],
    }
    if tools:
        body["tools"] = [_wire_tool(spec) for spec in tools]
    if stream and include_stream_usage:
        body["stream_options"] = {"include_usage": True}
    if temperature is not None:
        body["temperature"] = temperature
    data = canonical_json(body).encode("utf-8")
    if len(data) > max_request_bytes:
        raise ServiceError(
            "model_request_too_large",
            "размер запроса превышает локальный лимит",
            {"measured_bytes": len(data), "limit": max_request_bytes},
        )
    return WireRequest(body=body, payload=data, sha256=hashlib.sha256(data).hexdigest())


def _wire_message(
    message: JsonObject,
    *,
    reasoning_echo: bool = True,
    reasoning_wire_field: str = "reasoning_content",
) -> JsonObject:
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
            reasoning = message.get("reasoning_content")
            if reasoning_echo and isinstance(reasoning, str) and reasoning:
                wire[reasoning_wire_field] = reasoning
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
