"""Contract tests for availability-aware tools.list.v2."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

import serafima_plugin_api as api
import serafima_plugin_sdk as sdk

CORPUS = json.loads((Path(__file__).parent / "data/availability-v1.json").read_text())
POSITIVE = CORPUS["positive"]


def test_tools_list_v2_positive() -> None:
    value = copy.deepcopy(POSITIVE["tools"])
    assert sdk.validate_tools_list_v2_output(value, "output") == value


@pytest.mark.parametrize(
    "vector",
    [row for row in CORPUS["negative"] if row["validator"] == "tools"],
    ids=lambda vector: vector["name"],
)
def test_tools_list_v2_negative(vector: dict) -> None:
    with pytest.raises(api.ConfigError):
        sdk.validate_tools_list_v2_output(vector["value"], "output")


def test_tools_list_v2_requires_valid_json() -> None:
    value = copy.deepcopy(POSITIVE["tools"])
    value["tools"][0]["input_schema"]["unknown"] = object()
    with pytest.raises(api.ConfigError):
        sdk.validate_tools_list_v2_output(value, "output")


@pytest.mark.asyncio
async def test_v2_client_preserves_v1_call_payload() -> None:
    calls = []

    async def listed(payload, context):
        calls.append(payload)
        return copy.deepcopy(POSITIVE["tools"])

    async def called(payload, context):
        calls.append(payload)
        return {"status": "error", "code": "unavailable", "message": "Unavailable"}

    client = sdk.ToolsV2Client(listed, called)
    assert await client.list_v2(None) == POSITIVE["tools"]
    result = await client.call_v1("work_report_start", {}, "call-a", None)
    assert result["code"] == "unavailable"
    assert calls == [
        {"invocation_context": None},
        {
            "name": "work_report_start",
            "arguments": {},
            "tool_call_id": "call-a",
            "invocation_context": None,
        },
    ]
