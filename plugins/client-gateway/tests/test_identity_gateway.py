import json
from dataclasses import asdict

import pytest

from serafima_client_gateway.plugin import (
    create_ui_text_identity,
    create_ui_text_identity_cabinet,
)
from serafima_client_gateway.ui_wire import UiSession, build_ui_hello, d_hello
from serafima_plugin_api import ServiceError

from harness_env import build_ui, make_ui_text_d_config
from test_dispatch import submit_request
from test_receipts import offer_payload
from test_wire import FakeWebSocket
from test_workspace_gateway import build_workspace


def identity(tmp_path, monkeypatch, cabinet=False):
    ordinary, env, assistant = build_ui(tmp_path, monkeypatch, text=True, outcomes=True)
    config = asdict(ordinary._config)
    config["conversations"] = list(config["conversations"])
    if cabinet:
        config.update(
            connection_dir_env="IDENTITY_TEST_CONNECTION",
            credential_instance_id="gitlab",
        )
        monkeypatch.setenv("IDENTITY_TEST_CONNECTION", str(tmp_path / "connection"))
    instance = (
        create_ui_text_identity_cabinet if cabinet else create_ui_text_identity
    )(config, env)
    env.bind_plugin(instance)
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
    assert "workspace_directory" not in env._services
    assert not any(
        contract.startswith("workspace.") for contract in instance.requires.values()
    )
    return instance, env, assistant


@pytest.mark.asyncio
@pytest.mark.parametrize("cabinet", [False, True])
async def test_identity_directory_has_no_workspace_binding_and_ensures_only_configured_scopes(
    tmp_path, monkeypatch, cabinet
):
    instance, env, assistant = identity(tmp_path, monkeypatch, cabinet)
    await instance.open()
    try:
        value = await instance._directory_wire({})
        assert set(value) == {"provider_instance_id", "resource_revision", "hello"}
        assert value["provider_instance_id"] == "assistant-test"
        assert value["resource_revision"] == "ws1"
        assert value["hello"] == d_hello(make_ui_text_d_config(), "serafima.text.v2")
        assert assistant.calls == [
            ("ensure", {"conversation_id": "c1"}),
            ("ensure", {"conversation_id": "c2"}),
        ]
        if cabinet:
            assert instance._store is not None
    finally:
        await instance.close()


@pytest.mark.asyncio
async def test_identity_guessed_scope_or_arguments_refused_before_assistant_or_receipt_state(
    tmp_path, monkeypatch
):
    instance, env, assistant = identity(tmp_path, monkeypatch)
    await instance.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await instance.provides["text.dispatch.v1"](
                submit_request(conversation_id="guessed"), None
            )
        assert exc.value.code == "not_found"
        payload = offer_payload()
        payload["target"]["destination"] = "guessed"
        with pytest.raises(ServiceError) as exc:
            await instance.provides["delivery.offer.v0"](payload, None)
        assert exc.value.code == "not_found"
        with pytest.raises(ServiceError) as exc:
            await instance._directory_wire({"conversation_id": "guessed"})
        assert exc.value.code == "bad_request"
        assert assistant.calls == []
        assert (
            await instance.provides["delivery.lookup.v0"]({"message_id": "msg-1"}, None)
        )["lookup"] == "not_found"
    finally:
        await instance.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["binding", "ensure_provider", "ensure_id"])
async def test_identity_foreign_binding_or_ensure_ack_refused_before_submit(
    tmp_path, monkeypatch, fault
):
    instance, env, assistant = identity(tmp_path, monkeypatch)
    if fault == "binding":
        env._instance_json["bindings"]["assistant_history"] = "foreign"
    else:

        async def wrong(payload, context):
            return {
                "conversation_ref": {
                    "provider_instance_id": (
                        "foreign" if fault == "ensure_provider" else "assistant-test"
                    ),
                    "conversation_id": (
                        "foreign"
                        if fault == "ensure_id"
                        else payload["conversation_id"]
                    ),
                }
            }

        env._services["assistant_ensure"] = wrong
    await instance.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await instance.provides["text.dispatch.v1"](submit_request(), None)
        assert exc.value.code == "directory_unavailable"
        assert assistant.calls == []
    finally:
        await instance.close()


@pytest.mark.asyncio
async def test_identity_refresh_wire_unchanged_and_regular_chat_works_without_workspace(
    tmp_path, monkeypatch
):
    instance, env, assistant = identity(tmp_path, monkeypatch)
    await instance.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "dir", "op": "text.directory", "input": {}})],
        env=env,
    )
    hello = build_ui_hello(
        "ui-gw-test",
        d_hello(make_ui_text_d_config(), "serafima.text.v2"),
        directory_enabled=True,
    )
    try:
        await UiSession(
            ws, env, hello, directory_handler=instance._directory_wire
        ).run()
        frames = [json.loads(value) for value in ws.sent]
        assert frames[0]["features"] == ["catalog.v1", "text.v2", "text.directory.v1"]
        assert frames[1]["result"]["hello"] == frames[0]["text_hello"]
        result = await instance.provides["text.dispatch.v1"](submit_request(), None)
        assert result["conversation_id"] == "c1"
        assert assistant.submit_count == 1
    finally:
        await instance.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_disabling_workspace_keeps_prior_receipts_but_grants_only_static_scopes(
    tmp_path, monkeypatch
):
    workspace, _, _ = build_workspace(tmp_path, monkeypatch)
    await workspace.open()
    payload = offer_payload()
    payload["target"]["destination"] = "old"
    try:
        receipt = await workspace.provides["delivery.offer.v0"](payload, None)
    finally:
        await workspace.close()
    instance, env, assistant = identity(tmp_path, monkeypatch)
    await instance.open()
    try:
        assert (
            await instance.provides["delivery.lookup.v0"]({"message_id": "msg-1"}, None)
        )["receipt"] == receipt
        payload["message_id"] = "new-unconfigured"
        with pytest.raises(ServiceError) as exc:
            await instance.provides["delivery.offer.v0"](payload, None)
        assert exc.value.code == "not_found"
        assert assistant.calls == []
        result = await instance.provides["text.dispatch.v1"](submit_request(), None)
        assert result["conversation_id"] == "c1"
        assert assistant.submit_count == 1
    finally:
        await instance.close()
    workspace, env, assistant = build_workspace(tmp_path, monkeypatch)
    await workspace.open()
    try:
        admitted = await workspace.provides["delivery.offer.v0"](payload, None)
        assert admitted["message_id"] == "new-unconfigured"
        assert (
            await workspace.provides["delivery.lookup.v0"](
                {"message_id": "msg-1"}, None
            )
        )["receipt"] == receipt
        request = submit_request(conversation_id="old", input_id="retained-input")
        result = await workspace.provides["text.dispatch.v1"](request, None)
        assert result["conversation_id"] == "old"
        sent = dict(assistant.calls)["submit"]
        assert sent["conversation_id"] == "old"
        assert sent["input_id"] == "retained-input"
    finally:
        await workspace.close()
