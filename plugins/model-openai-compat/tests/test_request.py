from __future__ import annotations

import hashlib
import json
from copy import deepcopy

import pytest
from serafima_plugin_api import ServiceError

from serafima_model_openai_compat.request import build_request

from conftest import (
    ALIAS,
    SYSTEM,
    TOOL_NAME,
    USER,
    data_path,
    text_input,
    tool_history_input,
)

MAX_BYTES = 900000


def test_text_mapping_fields() -> None:
    request = build_request(
        text_input(tools=[]), model_alias=ALIAS, max_request_bytes=MAX_BYTES
    )
    assert set(request.body) == {"model", "messages", "stream", "max_tokens"}
    assert request.body["model"] == ALIAS
    assert request.body["stream"] is True
    assert request.body["max_tokens"] == 512
    assert request.body["messages"] == [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": USER},
    ]


def test_tools_mapping_from_fixture() -> None:
    payload = json.loads(data_path("request_text.json").read_text("utf-8"))
    request = build_request(payload, model_alias=ALIAS, max_request_bytes=MAX_BYTES)
    expected = json.loads(json.dumps(payload["tools"][0]))
    wire_tools = request.body["tools"]
    assert isinstance(wire_tools, list) and len(wire_tools) == 1
    tool = wire_tools[0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == expected["name"]
    assert tool["function"]["description"] == expected["description"]
    assert tool["function"]["parameters"] == expected["input_schema"]


def test_tool_calls_and_tool_message_mapping() -> None:
    request = build_request(
        tool_history_input(), model_alias=ALIAS, max_request_bytes=MAX_BYTES
    )
    messages = request.body["messages"]
    assistant = messages[2]
    assert assistant["role"] == "assistant"
    assert assistant["content"] is None
    assert assistant["tool_calls"] == [
        {
            "id": "call_a",
            "type": "function",
            "function": {
                "name": TOOL_NAME,
                "arguments": '{"end_line":40,"start_line":5}',
            },
        }
    ]
    assert messages[3] == {
        "role": "tool",
        "tool_call_id": "call_a",
        "content": messages[3]["content"],
    }
    assert '"tool_call_id":"call_a"' in request.payload.decode("utf-8")


def test_empty_tools_omitted() -> None:
    request = build_request(
        text_input(tools=[]), model_alias=ALIAS, max_request_bytes=MAX_BYTES
    )
    assert "tools" not in request.body


def test_bytes_hash_deterministic() -> None:
    payload = text_input()
    first = build_request(payload, model_alias=ALIAS, max_request_bytes=MAX_BYTES)
    second = build_request(payload, model_alias=ALIAS, max_request_bytes=MAX_BYTES)
    assert first.payload == second.payload
    assert first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(first.payload).hexdigest()
    text = first.payload.decode("utf-8")
    assert text == json.dumps(
        json.loads(text), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def test_unicode_measured_in_bytes() -> None:
    payload = text_input()
    request = build_request(payload, model_alias=ALIAS, max_request_bytes=MAX_BYTES)
    assert len(request.payload) == len(request.payload.decode("utf-8").encode("utf-8"))


def test_request_too_large() -> None:
    request = build_request(
        text_input(), model_alias=ALIAS, max_request_bytes=MAX_BYTES
    )
    measured = len(request.payload)
    with pytest.raises(ServiceError) as exc_info:
        build_request(text_input(), model_alias=ALIAS, max_request_bytes=measured - 1)
    assert exc_info.value.code == "model_request_too_large"
    assert exc_info.value.details == {"measured_bytes": measured, "limit": measured - 1}


def test_input_not_mutated() -> None:
    payload = tool_history_input()
    snapshot = deepcopy(payload)
    build_request(payload, model_alias=ALIAS, max_request_bytes=MAX_BYTES)
    assert payload == snapshot


def test_non_stream_omits_stream_options() -> None:
    request = build_request(
        text_input(tools=[]),
        model_alias=ALIAS,
        max_request_bytes=MAX_BYTES,
        stream=False,
        include_stream_usage=True,
    )
    assert request.body["stream"] is False
    assert "stream_options" not in request.body
