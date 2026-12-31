"""Tests for reasoning_content/reasoning round-trip, stream_options, and provider_finish_reason."""

from __future__ import annotations

import json

from serafima_model_openai_compat.config import parse_config
from serafima_model_openai_compat.diagnostics import CallDiagnostics, response_event
from serafima_model_openai_compat.request import build_request
from serafima_model_openai_compat.response import (
    ResponseAssembler,
    assemble_json_completion,
)

from conftest import ALIAS, SYSTEM, TOOL_NAME, USER


def test_sse_and_json_preserve_reasoning_content_and_alias() -> None:
    assembler = ResponseAssembler()
    assembler.feed(
        json.dumps(
            {
                "model": "reasoner-1",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "reasoning": "step 1; ",
                        },
                        "finish_reason": None,
                    }
                ],
            }
        )
    )
    assembler.feed(
        json.dumps(
            {
                "model": "reasoner-1",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "reasoning_content": "step 2",
                            "content": "done",
                        },
                        "finish_reason": "stop",
                    }
                ],
            }
        )
    )
    assembler.feed("[DONE]")
    res = assembler.finish()
    assert res.reasoning_seen is True
    assert res.provider_finish_reason == "stop"
    assert res.output["message"]["reasoning_content"] == "step 1; step 2"

    raw_json = json.dumps(
        {
            "model": "reasoner-1",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "reasoning": "json thought",
                        "content": "ok",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        }
    ).encode("utf-8")
    jres = assemble_json_completion(raw_json)
    assert jres.reasoning_seen is True
    assert jres.provider_finish_reason == "stop"
    assert jres.output["message"]["reasoning_content"] == "json thought"


def test_request_echoes_reasoning_field_and_optional_params() -> None:
    payload = {
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER},
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "checking status first",
                "tool_calls": [
                    {"id": "c1", "name": TOOL_NAME, "arguments": {"start_line": 1}}
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "{}"},
        ],
        "tools": [],
        "max_output_tokens": 32768,
    }
    req_on = build_request(
        payload,
        model_alias=ALIAS,
        max_request_bytes=100000,
        reasoning_echo=True,
        reasoning_wire_field="reasoning",
        include_stream_usage=True,
        temperature=0.2,
    )
    assert req_on.body["messages"][2]["reasoning"] == "checking status first"
    assert req_on.body["stream_options"] == {"include_usage": True}
    assert req_on.body["temperature"] == 0.2

    req_off = build_request(
        payload,
        model_alias=ALIAS,
        max_request_bytes=100000,
        reasoning_echo=False,
    )
    assert "reasoning_content" not in req_off.body["messages"][2]
    assert "reasoning" not in req_off.body["messages"][2]

    cfg = parse_config(
        {
            "endpoint_url": "https://gw.example/v1",
            "model_alias": ALIAS,
            "ca_file": None,
            "connect_timeout_seconds": 5,
            "read_idle_timeout_seconds": 30,
            "request_deadline_seconds": 60,
            "max_concurrent_requests": 2,
            "max_request_bytes": 100000,
            "max_response_bytes": 100000,
            "reasoning_wire_field": "reasoning",
            "reasoning_echo": True,
            "include_stream_usage": True,
            "temperature": 0.0,
        }
    )
    assert cfg.reasoning_wire_field == "reasoning"
    assert cfg.include_stream_usage is True
    assert cfg.temperature == 0.0

    diag = CallDiagnostics(
        endpoint_url="https://gw.example/v1/chat/completions",
        requested_alias=ALIAS,
        wire_body={},
        request_sha256="a" * 64,
        provider_finish_reason="end_turn",
        reasoning_seen=True,
    )
    evt = response_event(diag)
    assert evt["provider_finish_reason"] == "end_turn"
    assert evt["reasoning_seen"] is True


def test_reasoning_seen_from_chunks_when_gateway_reports_zero_usage_counters() -> None:
    assembler = ResponseAssembler()
    assembler.feed(
        json.dumps(
            {
                "model": "glm-max",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "reasoning_content": "internal chain",
                        },
                        "finish_reason": None,
                    }
                ],
            }
        )
    )
    assembler.feed(
        json.dumps(
            {
                "model": "glm-max",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": "answer"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 12,
                    "total_tokens": 32,
                    "prompt_tokens_details": {"cached_tokens": 0},
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            }
        )
    )
    assembler.feed("[DONE]")
    sse_res = assembler.finish()
    assert sse_res.reasoning_seen is True
    assert sse_res.usage is not None
    assert sse_res.usage["reasoning_tokens"] == 0
    assert sse_res.usage["cached_prompt_tokens"] == 0

    raw_json = json.dumps(
        {
            "model": "glm-max",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "reasoning_content": "json chain",
                        "content": "answer",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 20,
                "completion_tokens": 12,
                "total_tokens": 32,
                "prompt_tokens_details": {"cached_tokens": 0},
                "completion_tokens_details": {"reasoning_tokens": 0},
            },
        }
    ).encode("utf-8")
    json_res = assemble_json_completion(raw_json)
    assert json_res.reasoning_seen is True
    assert json_res.usage is not None
    assert json_res.usage["reasoning_tokens"] == 0
    assert json_res.usage["cached_prompt_tokens"] == 0
