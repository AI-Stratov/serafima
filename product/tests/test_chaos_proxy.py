"""Tests for the deterministic L0 Chaos and Trace-Replay loopback proxy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from serafima_model_openai_compat.client import OpenAICompatClient
from serafima_model_openai_compat.config import parse_config
from serafima_plugin_api import JsonObject, ServiceError

from evals.chaos_proxy import (
    ChaosOpenAIProxy,
    ScriptedResponse,
    _json_bytes,
    _sse_tool_calls_response,
    run_benchmark,
)


def _client(base_url: str) -> OpenAICompatClient:
    cfg = parse_config(
        {
            "endpoint_url": base_url,
            "model_alias": "test-model",
            "ca_file": None,
            "connect_timeout_seconds": 2.0,
            "read_idle_timeout_seconds": 2.0,
            "request_deadline_seconds": 5.0,
            "max_concurrent_requests": 2,
            "max_request_bytes": 512_000,
            "max_response_bytes": 1_048_576,
        }
    )
    return OpenAICompatClient(cfg, token=None)


def _prompt() -> JsonObject:
    return cast(
        JsonObject,
        {
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "Run check."},
            ],
            "tools": [
                {
                    "name": "read_status",
                    "description": "Reads status",
                    "input_schema": {
                        "type": "object",
                        "properties": {"service": {"type": "string"}},
                        "required": ["service"],
                        "additionalProperties": False,
                    },
                }
            ],
            "max_output_tokens": 128,
        },
    )


def test_chaos_proxy_benchmark_all_scenarios_pass() -> None:
    report = run_benchmark()
    assert report["passed_scenarios"] == report["total_scenarios"]
    assert report["fail_closed_rate"] == 1.0
    assert report["elapsed_ms"] < 5000
    assert all(ok is True for ok in report["scenarios"].values())


@pytest.mark.asyncio
async def test_chaos_proxy_trace_replay_jsonl_file(tmp_path: Path) -> None:
    trace_file = tmp_path / "replay.jsonl"
    rows = [
        {
            "kind": "sse_tool_calls",
            "model": "replay-m",
            "tool_calls": [
                {
                    "id": "call_1",
                    "name": "read_status",
                    "arguments": {"service": "db"},
                }
            ],
        },
        {
            "kind": "sse_text",
            "model": "replay-m",
            "content": "ok",
        },
    ]
    trace_file.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )
    with ChaosOpenAIProxy.from_jsonl_trace(trace_file) as proxy:
        client = _client(proxy.base_url)
        try:
            first = await client.complete(_prompt())
            second = await client.complete(_prompt())
        finally:
            await client.close()
        assert first.output["finish_reason"] == "tool_calls"
        assert first.output["message"]["tool_calls"][0]["id"] == "call_1"
        assert second.output["finish_reason"] == "stop"
        assert second.output["message"]["content"] == "ok"
        assert len(proxy.requests) == 2
        assert proxy.requests[0].path.endswith("/chat/completions")


@pytest.mark.asyncio
async def test_duplicate_tool_call_id_rejected_in_sse_and_json() -> None:
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(
            _sse_tool_calls_response(
                [
                    ("dup-1", "read_status", {"service": "api"}),
                    ("dup-1", "read_status", {"service": "db"}),
                ]
            )
        )
        proxy.enqueue(
            ScriptedResponse(
                status=200,
                content_type="application/json",
                body=_json_bytes(
                    {
                        "id": "cmpl-dup",
                        "model": "test-model",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": None,
                                    "tool_calls": [
                                        {
                                            "id": "dup-2",
                                            "type": "function",
                                            "function": {
                                                "name": "read_status",
                                                "arguments": '{"service":"api"}',
                                            },
                                        },
                                        {
                                            "id": "dup-2",
                                            "type": "function",
                                            "function": {
                                                "name": "read_status",
                                                "arguments": '{"service":"db"}',
                                            },
                                        },
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    }
                ),
            )
        )
        client = _client(proxy.base_url)
        try:
            with pytest.raises(ServiceError) as exc_sse:
                await client.complete(_prompt())
            assert exc_sse.value.code == "model_protocol_error"

            with pytest.raises(ServiceError) as exc_json:
                await client.complete(_prompt())
            assert exc_json.value.code == "model_protocol_error"
        finally:
            await client.close()
