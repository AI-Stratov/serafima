import asyncio
import json
from pathlib import Path

import pytest

from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import failure_event_id_from_ref, work_failure_id

from harness_env import TOKEN, build, build_ui
from test_projection import get_request, history_request, work_trigger
from ws_client import UI_PROTOCOL, UI_WS_PATH, ws_connect


def failure_trigger():
    work = {"provider_instance_id": "work", "work_id": "work1"}
    ref = {"work_ref": work, "failure_id": work_failure_id(work), "sha256": "f" * 64}
    return {
        "source_kind": "work_failure",
        "event_id": failure_event_id_from_ref(ref),
        "failure_ref": ref,
        "goal": "Проверить репозиторий",
        "reply_to": {"route": "text:gateway-test", "destination": "c1"},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("trigger", [work_trigger(), failure_trigger()])
async def test_v3_get_and_history_project_both_owned_outcomes_to_generic_v2(
    tmp_path, monkeypatch, trigger
):
    plugin, env, assistant = build(tmp_path, monkeypatch, outcomes=True)
    assistant.turn = assistant.turn_view(
        "c1",
        state="answered",
        reply_id="reply1",
        text="Сохранённое уведомление",
        trigger=trigger,
    )
    await plugin.open()
    try:
        handler = plugin.provides["text.dispatch.v1"]
        assert "text.dispatch.v0" not in plugin.provides
        assert plugin.requires["assistant_get"] == "assistant.get.v3"
        assert plugin.requires["assistant_history"] == "assistant.history.v3"
        get = await handler(get_request(), None)
        page = await handler(history_request(), None)
        assert get == page["entries"][0]
        projected = get["trigger"]
        assert set(projected) == {
            "kind",
            "event_id",
            "source_ref",
            "event_kind",
            "payload",
        }
        assert projected["kind"] == "programmatic"
        assert projected["event_kind"] == trigger["source_kind"]
        assert (
            json.loads(projected["source_ref"])
            == trigger[
                (
                    "accepted_result_ref"
                    if trigger["source_kind"] == "work_result"
                    else "failure_ref"
                )
            ]
        )
        assert projected["payload"] == {"goal": trigger["goal"]}
        assert get["reply"]["text"] == "Сохранённое уведомление"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_legacy_reader_refuses_failure_instead_of_forging_accepted_result(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view("c1", trigger=failure_trigger())
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as caught:
            await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert caught.value.code == "failed"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["scope", "malformed", "oversize"])
async def test_v3_invalid_source_or_scope_is_rejected(tmp_path, monkeypatch, fault):
    plugin, env, assistant = build(tmp_path, monkeypatch, outcomes=True)
    source = failure_trigger()
    assistant.turn = assistant.turn_view("c1", trigger=source)
    request = get_request()
    if fault == "scope":
        request["conversation_id"] = "unconfigured"
    elif fault == "malformed":
        source["failure_ref"]["failure_id"] = "0" * 64
    else:
        source["goal"] = "x" * 8001
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as caught:
            await plugin.provides["text.dispatch.v1"](request, None)
        assert caught.value.code == ("not_found" if fault == "scope" else "failed")
        if fault == "scope":
            assert assistant.calls == []
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_new_ui_factory_advertises_v2_and_refuses_v1_handshake(
    tmp_path, monkeypatch
):
    (
        plugin,
        env,
        _,
    ) = build_ui(tmp_path, monkeypatch, text=True, outcomes=True)
    await plugin.open()
    serve = asyncio.create_task(plugin.run())
    try:
        async with asyncio.timeout(5):
            while not plugin._server.transport_listening:
                await asyncio.sleep(0.005)
        from harness_env import EPHEMERAL_CERT_FILE

        cert = EPHEMERAL_CERT_FILE
        ui = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=cert,
        )
        hello = json.loads((await ui.receive()).data)
        assert hello["features"] == ["catalog.v1", "text.v2"]
        assert hello["text_hello"]["protocol"] == "serafima.text.v2"
        await ui.close()
        wrong = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=("serafima.text.v1",),
            target="/text/v2/ws",
            ca_file=cert,
        )
        assert not wrong.accepted
        right = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=("serafima.text.v2",),
            target="/text/v2/ws",
            ca_file=cert,
        )
        assert right.accepted and right.subprotocol == "serafima.text.v2"
        assert (
            json.loads((await right.receive()).data)["protocol"] == "serafima.text.v2"
        )
        await right.close()
    finally:
        await plugin.close()
        await asyncio.gather(serve, return_exceptions=True)
        await env.cancel_spawned()
