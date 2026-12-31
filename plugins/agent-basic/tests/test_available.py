"""Optional tool status preserves preflight and model-call budgets."""

import copy
import json

import pytest
from serafima_plugin_api import ServiceError, identify_package
from serafima_plugin_sdk import PluginHarness

from serafima_agent_basic.plugin import create_available
from test_context import history, call, response, assistant, ENVELOPE, TOOLS


class Services:
    def __init__(self, models):
        self.models = list(models)
        self.records = []

    async def __call__(self, ref, payload, context):
        self.records.append((ref.contract, copy.deepcopy(payload)))
        if ref.contract == "tools.list.v2":
            return {
                "tools": copy.deepcopy(TOOLS),
                "providers": [
                    {
                        "provider_instance_id": "healthy",
                        "tool_names": ["lookup"],
                        "status": "available",
                        "reason": None,
                    },
                    {
                        "provider_instance_id": "work",
                        "tool_names": ["work_report_start"],
                        "status": "unavailable",
                        "reason": {"code": "area_unavailable", "area_id": "works"},
                    },
                ],
            }
        if ref.contract == "model.complete.v0":
            return self.models.pop(0)
        raise AssertionError("Unavailable or malformed batch dispatched")


def harness(tmp_path, services, **limits):
    return PluginHarness(
        create_available,
        {"max_model_calls": 2, "max_tool_calls": 1, "max_output_tokens": 512, **limits},
        "agent",
        tmp_path,
        identify_package("serafima-agent-basic", "serafima_agent_basic"),
        stubs={"model": services, "tools_list": services, "tools_call": services},
    )


@pytest.mark.asyncio
async def test_known_unavailable_result_without_advertising_or_dispatch_and_exhausted_budget(
    tmp_path,
):
    services = Services(
        [
            response(assistant(calls=[call(name="work_report_start")]), "tool_calls"),
            response(assistant("Unavailable")),
        ]
    )
    original = history()
    async with harness(tmp_path, services) as instance:
        output = await instance.invoke(
            "agent.execute.v1", {"messages": original, "invocation_context": ENVELOPE}
        )
    models = [row for kind, row in services.records if kind == "model.complete.v0"]
    assert models[0]["tools"] == TOOLS
    assert models[1]["tools"] == []
    assert models[0]["messages"][0] == original[0]
    assert "сейчас недоступны" in models[0]["messages"][-1]["content"]
    assert models[0]["messages"][1]["content"].startswith(original[1]["content"])
    assert original == history()
    assert (
        json.loads(output["appended_messages"][1]["content"])["code"] == "unavailable"
    )
    assert output["model_calls"] == 2 and output["tool_calls"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "batch,code",
    [
        (
            [call(name="lookup"), call(call_id="c2", name="work_report_start")],
            "agent_tool_limit",
        ),
        ([call(name="lookup"), call(name="work_report_start")], "model_protocol_error"),
    ],
)
async def test_whole_batch_refused_before_any_effect(tmp_path, batch, code):
    services = Services([response(assistant(calls=batch), "tool_calls")])
    async with harness(tmp_path, services) as instance:
        with pytest.raises(ServiceError) as caught:
            await instance.invoke(
                "agent.execute.v1",
                {"messages": history(), "invocation_context": ENVELOPE},
            )
    assert caught.value.code == code
    assert all(kind != "tools.call.v1" for kind, row in services.records)


@pytest.mark.asyncio
async def test_unknown_tool_returns_recoverable_error_result(tmp_path):
    services = Services(
        [
            response(assistant(calls=[call(name="foreign_tool")]), "tool_calls"),
            response(assistant("Recovered from unknown tool")),
        ]
    )
    async with harness(tmp_path, services) as instance:
        output = await instance.invoke(
            "agent.execute.v1",
            {"messages": history(), "invocation_context": ENVELOPE},
        )
    tool_payload = json.loads(output["appended_messages"][1]["content"])
    assert output["appended_messages"][1]["role"] == "tool"
    assert tool_payload["status"] == "error"
    assert tool_payload["code"] == "unknown_tool"
    assert tool_payload["execution_state"] == "rejected_before_execution"
    assert "lookup" in tool_payload["message"]
    assert output["text"] == "Recovered from unknown tool"
    assert output["model_calls"] == 2 and output["tool_calls"] == 1
    assert all(kind != "tools.call.v1" for kind, _ in services.records)


@pytest.mark.asyncio
async def test_invalid_tool_arguments_returns_recoverable_error_result(tmp_path):
    bad_call = {
        **call(name="lookup"),
        "arguments": {},
        "arguments_error": "arguments инструмента не является корректным JSON",
        "raw_arguments": "{oops",
    }
    services = Services(
        [
            response(assistant(calls=[bad_call]), "tool_calls"),
            response(assistant("Recovered from bad args")),
        ]
    )
    async with harness(tmp_path, services) as instance:
        output = await instance.invoke(
            "agent.execute.v1",
            {"messages": history(), "invocation_context": ENVELOPE},
        )
    tool_payload = json.loads(output["appended_messages"][1]["content"])
    assert output["appended_messages"][1]["role"] == "tool"
    assert tool_payload["status"] == "error"
    assert tool_payload["code"] == "invalid_tool_arguments"
    assert tool_payload["execution_state"] == "rejected_before_execution"
    assert output["text"] == "Recovered from bad args"
    assert all(kind != "tools.call.v1" for kind, _ in services.records)
