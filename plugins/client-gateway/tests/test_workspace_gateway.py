import json

import pytest

from serafima_client_gateway.ui_wire import UiSession, build_ui_hello, d_hello
from serafima_client_gateway.workspace_gateway import WorkspaceGatewayPlugin
from serafima_plugin_api import ServiceError

from harness_env import build_ui, make_ui_text_d_config
from test_dispatch import submit_request
from test_receipts import offer_payload
from test_wire import FakeWebSocket
from test_workspace_directory import directory


def build_workspace(tmp_path, monkeypatch):
    ordinary, env, assistant = build_ui(tmp_path, monkeypatch, text=True, outcomes=True)
    issued = directory()
    issued["provider_instance_id"] = "assistant-test"
    for row in issued["conversations"]:
        row["conversation_ref"]["provider_instance_id"] = "assistant-test"

    async def read(payload, context):
        assert payload == {}
        return issued

    env._services["workspace_directory"] = read
    plugin = WorkspaceGatewayPlugin(ordinary._config, env)
    env.bind_plugin(plugin)
    env._instance_json["bindings"] = {
        alias: "assistant-test"
        for alias in (
            "assistant_ensure",
            "assistant_submit",
            "assistant_get",
            "assistant_cancel",
            "assistant_history",
        )
    }
    env._instance_json["bindings"]["workspace_directory"] = "workspace"
    return plugin, env, assistant


@pytest.mark.asyncio
async def test_workspace_dispatch_only_issued_scopes_before_assistant_calls(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build_workspace(tmp_path, monkeypatch)
    await plugin.open()
    try:
        for guessed in ("c1", "project-valid", "task-valid"):
            with pytest.raises(ServiceError) as exc:
                await plugin.provides["text.dispatch.v1"](
                    submit_request(conversation_id=guessed), None
                )
            assert exc.value.code == "not_found"
        assert assistant.calls == []
        result = await plugin.provides["text.dispatch.v1"](
            submit_request(conversation_id="old"), None
        )
        assert result["conversation_id"] == "old"
        assert assistant.submit_count == 1
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_directory_hello_and_refresh_ignore_static_config_and_reject_scope_arguments(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build_workspace(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {"rpc_id": "refresh", "op": "text.directory", "input": {}}
            ),
            FakeWebSocket.frame(
                {
                    "rpc_id": "guess",
                    "op": "text.directory",
                    "input": {"conversation_id": "guessed"},
                }
            ),
        ],
        env=env,
    )
    hello = build_ui_hello(
        "ui-gw-test",
        d_hello(make_ui_text_d_config(), "serafima.text.v2"),
        directory_enabled=True,
    )
    try:
        await UiSession(ws, env, hello, directory_handler=plugin._directory_wire).run()
        frames = [json.loads(value) for value in ws.sent]
        assert frames[0]["features"] == ["catalog.v1", "text.v2", "text.directory.v1"]
        assert [
            row["conversation_id"] for row in frames[0]["text_hello"]["conversations"]
        ] == ["first", "old"]
        responses = {value["rpc_id"]: value for value in frames[1:]}
        assert (
            responses["refresh"]["result"]["provider_instance_id"] == "assistant-test"
        )
        assert responses["refresh"]["result"]["hello"] == frames[0]["text_hello"]
        assert responses["guess"]["error"]["code"] == "bad_request"
        assert assistant.calls == []
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_foreign_directory_refuses_before_assistant_or_receipt_mutation(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build_workspace(tmp_path, monkeypatch)
    foreign = directory()

    async def read(payload, context):
        return foreign

    env._services["workspace_directory"] = read
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v1"](
                submit_request(conversation_id="first"), None
            )
        assert exc.value.code == "directory_unavailable"
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["delivery.offer.v0"](offer_payload(), None)
        assert exc.value.code == "directory_unavailable"
        assert assistant.calls == []
        assert (
            await plugin.provides["delivery.lookup.v0"]({"message_id": "msg-1"}, None)
        )["lookup"] == "not_found"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_archived_delivery_receipt_survives_workspace_gateway_restart(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build_workspace(tmp_path, monkeypatch)
    payload = offer_payload()
    payload["target"]["destination"] = "old"
    await plugin.open()
    try:
        receipt = await plugin.provides["delivery.offer.v0"](payload, None)
    finally:
        await plugin.close()
    plugin, env, assistant = build_workspace(tmp_path, monkeypatch)
    await plugin.open()
    try:
        assert (
            await plugin.provides["delivery.lookup.v0"]({"message_id": "msg-1"}, None)
        )["receipt"] == receipt
        assert await plugin.provides["delivery.offer.v0"](payload, None) == receipt
        assert assistant.calls == []
    finally:
        await plugin.close()
