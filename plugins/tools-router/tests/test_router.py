from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest
from serafima_plugin_api import ConfigError, ServiceError

from conftest import CONTEXT, ORIGIN, Env, Provider, call_payload, provider_config, spec
from serafima_tools_router.plugin import create

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "config",
    [
        None,
        {},
        {"providers": []},
        {"providers": "one"},
        {"providers": [1]},
        {"providers": [{}]},
        {"providers": ["a", "a"]},
        {"providers": [{"alias": "a", "optional": False, "tool_names": []}]},
        {
            "providers": [
                {"alias": "a", "optional": False, "tool_names": ["x"]},
                {"alias": "a", "optional": False, "tool_names": ["y"]},
            ]
        },
        {
            "providers": [
                {"alias": "a", "optional": False, "tool_names": ["dup"]},
                {"alias": "b", "optional": False, "tool_names": ["dup"]},
            ]
        },
        {"providers": [{"alias": "bad-name", "optional": False, "tool_names": ["x"]}]},
        {
            "providers": [{"alias": "a", "optional": False, "tool_names": ["x"]}],
            "other": 1,
        },
    ],
)
async def test_invalid_provider_config_rejected_before_calls(tmp_path, config):
    provider = Provider("a", [spec("x")])
    with pytest.raises(ConfigError):
        create(config, Env(tmp_path, {"a": provider}))
    assert provider.calls == provider.lists == []


async def test_catalog_and_dispatch_keep_both_provider_tools(rig):
    catalog = await rig.plugin.provides["tools.list.v2"](
        {"invocation_context": ORIGIN}, CONTEXT
    )
    assert [item["name"] for item in catalog["tools"]] == [
        "work_report_start",
        "gitlab_mr_analyze",
    ]
    for tool, provider in [("work_report_start", rig.a), ("gitlab_mr_analyze", rig.b)]:
        result = await rig.plugin.provides["tools.call.v1"](call_payload(tool), CONTEXT)
        assert result == {"status": "ok", "content": provider.name}
        payload, context = provider.calls[-1]
        assert payload == call_payload(tool) and context is CONTEXT
    assert len(rig.a.calls) == len(rig.b.calls) == 1


@pytest.mark.parametrize(
    "bindings",
    [{"report_list": "report"}, {"report_list": "report", "report_call": "different"}],
)
async def test_binding_pair_mismatch_never_reads_or_dispatches(tmp_path, bindings):
    provider = Provider("report", [spec("report")])
    plugin = create(
        provider_config({"report": provider}),
        Env(tmp_path, {"report": provider}, bindings),
    )
    with pytest.raises(ServiceError, match="bindings") as error:
        await plugin.provides["tools.list.v2"]({"invocation_context": None}, CONTEXT)
    assert error.value.code == "tools_configuration_error"
    assert provider.calls == provider.lists == []


@pytest.mark.parametrize(
    "catalog",
    [
        None,
        {"tools": "wrong"},
        {
            "tools": [
                {
                    "name": "bad-name",
                    "description": "x",
                    "input_schema": {"type": "object"},
                }
            ]
        },
        {"tools": [spec("duplicate"), spec("duplicate")]},
        {
            "tools": [
                {**spec("one"), "input_schema": {"type": "object", "bad": float("inf")}}
            ]
        },
    ],
)
async def test_malformed_provider_catalog_never_dispatches(rig, catalog):
    async def response(payload, context):
        return catalog

    rig.b.list_hook = response
    with pytest.raises(ServiceError) as error:
        await rig.plugin.provides["tools.list.v2"](
            {"invocation_context": ORIGIN}, CONTEXT
        )
    assert error.value.code == "tools_protocol_error"
    assert rig.a.calls == rig.b.calls == []


async def test_unknown_tool_does_not_dispatch(rig):
    result = await rig.plugin.provides["tools.call.v1"](
        call_payload("unknown"), CONTEXT
    )
    assert result["status"] == "error" and result["code"] == "unknown_tool"
    assert rig.a.calls == rig.b.calls == []


async def test_catalog_and_call_envelopes_do_not_share_mutable_provider_state(rig):
    original = call_payload()
    expected = deepcopy(original)

    async def tamper(payload, context):
        payload["invocation_context"]["nested"]["unchanged"] = False
        return {"tools": rig.a.tools}

    rig.a.list_hook = tamper
    catalog = await rig.plugin.provides["tools.list.v2"](
        {"invocation_context": original["invocation_context"]}, CONTEXT
    )
    catalog["tools"][0]["description"] = "changed"
    await rig.plugin.provides["tools.call.v1"](original, CONTEXT)
    assert original == expected
    assert rig.a.tools[0]["description"] == "work_report_start"
    assert rig.b.lists[-1][0] == {"invocation_context": ORIGIN}
    assert rig.b.calls[-1] == (expected, CONTEXT)


@pytest.mark.parametrize("phase", ["list", "call"])
async def test_cancellation_propagates_and_reaps_provider(rig, phase):
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def held(payload, context):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    setattr(rig.b, phase + "_hook", held)
    op = "tools.list.v2" if phase == "list" else "tools.call.v1"
    payload = {"invocation_context": ORIGIN} if phase == "list" else call_payload()
    task = asyncio.create_task(rig.plugin.provides[op](payload, CONTEXT))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert stopped.is_set()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_provider_errors_remain_errors(rig):
    failure = ServiceError("rate_limited", "Повтори позже", {"retry_after": 10})

    async def failed(payload, context):
        raise failure

    rig.b.call_hook = failed
    with pytest.raises(ServiceError) as error:
        await rig.plugin.provides["tools.call.v1"](call_payload(), CONTEXT)
    assert error.value is failure


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"invocation_context": 1},
        {"invocation_context": {"a": "x" * 9000}},
        {"invocation_context": None, "unexpected": True},
    ],
)
async def test_bad_list_input_never_calls_providers(rig, payload):
    with pytest.raises(ServiceError) as error:
        await rig.plugin.provides["tools.list.v2"](payload, CONTEXT)
    assert error.value.code == "bad_request"
    assert rig.a.lists == rig.b.lists == []
