"""Configured ownership survives optional failures without dispatch or replay."""

import asyncio
from types import SimpleNamespace

import pytest
from serafima_plugin_api import ServiceError

from conftest import CONTEXT, Env, Provider, call_payload, spec
from serafima_tools_router.available import create


class AvailableEnv(Env):
    def __init__(self, *args, unavailable=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.unavailable = set(unavailable)

    def availability(self):
        return SimpleNamespace(
            to_json=lambda: {
                "areas": [
                    {
                        "area_id": row.name,
                        "status": (
                            "unavailable"
                            if row.name in self.unavailable
                            else "available"
                        ),
                    }
                    for row in self.providers.values()
                ],
                "instances": [
                    {
                        "instance_id": row.name,
                        "area_id": row.name,
                        "status": (
                            "unavailable"
                            if row.name in self.unavailable
                            else "available"
                        ),
                    }
                    for row in self.providers.values()
                ],
            }
        )


def configured(tmp_path, *, unavailable=(), optional=True):
    a = Provider("report", [spec("work_report_start")])
    b = Provider("gitlab", [spec("gitlab_mr_analyze")])
    env = AvailableEnv(tmp_path, {"report": a, "gitlab": b}, unavailable=unavailable)
    config = {
        "providers": [
            {"alias": alias, "optional": optional, "tool_names": [row.tools[0]["name"]]}
            for alias, row in env.providers.items()
        ]
    }
    return create(config, env), env, a, b


@pytest.mark.asyncio
async def test_unavailable_is_known_without_list_or_effect_and_healthy_peer_works(
    tmp_path,
):
    plugin, env, a, b = configured(tmp_path, unavailable={"report"})
    output = await plugin.provides["tools.list.v2"](
        {"invocation_context": None}, CONTEXT
    )
    assert output == {
        "tools": [spec("gitlab_mr_analyze")],
        "providers": [
            {
                "provider_instance_id": "report",
                "tool_names": ["work_report_start"],
                "status": "unavailable",
                "reason": {"code": "area_unavailable", "area_id": "report"},
            },
            {
                "provider_instance_id": "gitlab",
                "tool_names": ["gitlab_mr_analyze"],
                "status": "available",
                "reason": None,
            },
        ],
    }
    result = await plugin.provides["tools.call.v1"](
        call_payload("work_report_start"), CONTEXT
    )
    assert result["code"] == "unavailable"
    assert a.lists == a.calls == []
    assert (await plugin.provides["tools.call.v1"](call_payload(), CONTEXT))[
        "status"
    ] == "ok"
    assert len(b.calls) == 1
    assert (await plugin.provides["tools.call.v1"](call_payload("unknown"), CONTEXT))[
        "code"
    ] == "unknown_tool"


@pytest.mark.asyncio
async def test_deadline_is_shared_cancels_and_joins_before_read_returns(
    tmp_path, monkeypatch
):
    from serafima_tools_router import available

    monkeypatch.setattr(available, "SECONDS", 0.01)
    plugin, env, a, b = configured(tmp_path)
    entered, joined = asyncio.Event(), asyncio.Event()

    async def held(payload, context):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            joined.set()

    a.list_hook = held
    output = await plugin.provides["tools.list.v2"](
        {"invocation_context": None}, CONTEXT
    )
    assert entered.is_set() and joined.is_set()
    assert [row["reason"] for row in output["providers"]] == [
        {"code": "read_deadline", "area_id": None},
        None,
    ]
    assert len(b.lists) == 1
    assert a.calls == b.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("owner"),
        RuntimeError("bug"),
        ServiceError("tools_protocol_error", "corrupt", {}),
    ],
)
async def test_owner_errors_are_not_optional_unavailability(tmp_path, error):
    plugin, env, a, b = configured(tmp_path)

    async def fail(payload, context):
        raise error

    a.list_hook = fail
    with pytest.raises(type(error)) as caught:
        await plugin.provides["tools.list.v2"]({"invocation_context": None}, CONTEXT)
    assert caught.value is error
    assert a.calls == b.calls == []


@pytest.mark.asyncio
async def test_foreign_healthy_spec_is_protocol_failure_not_new_grant(tmp_path):
    plugin, env, a, b = configured(tmp_path)
    a.tools = [spec("foreign_tool")]
    with pytest.raises(ServiceError) as caught:
        await plugin.provides["tools.list.v2"]({"invocation_context": None}, CONTEXT)
    assert caught.value.code == "tools_protocol_error"
    assert a.calls == b.calls == []


@pytest.mark.asyncio
async def test_caller_cancel_joins_provider_and_required_provider_stays_required(
    tmp_path, monkeypatch
):
    from serafima_tools_router import available

    monkeypatch.setattr(available, "SECONDS", 0.01)
    plugin, env, a, b = configured(tmp_path, optional=False)
    entered, joined = asyncio.Event(), asyncio.Event()

    async def held(payload, context):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            joined.set()

    a.list_hook = held
    task = asyncio.create_task(
        plugin.provides["tools.list.v2"]({"invocation_context": None}, CONTEXT)
    )
    await entered.wait()
    await asyncio.sleep(0.02)
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert joined.is_set()
    assert len(b.lists) == 1
    assert a.calls == b.calls == []
