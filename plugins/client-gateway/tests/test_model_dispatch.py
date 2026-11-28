import pytest

from serafima_plugin_api import ServiceError

from harness_env import build
from serafima_client_gateway.dispatch import DispatchService


def request(model=True):
    result = {
        "request_id": "req-1",
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "input-1",
        "text": "question",
        "mode": "queued",
    }
    if model:
        result["model_ref"] = {"model_id": "x", "catalog_revision": "catalog-1"}
    return result


@pytest.mark.asyncio
async def test_model_dispatch_keeps_selected_route_and_legacy_submit_separate(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    original = env.call
    model_calls = []

    async def call(alias, payload, context):
        if alias != "assistant_model_submit":
            return await original(alias, payload, context)
        model_calls.append(payload)
        return {
            "conversation_id": payload["conversation_id"],
            "input_id": payload["input_id"],
            "turn_id": "turn-1",
            "accepted_seq": 1,
            "requested_mode": "queued",
            "effective_mode": "queued",
            "target_turn_id": None,
            "result": "queued",
            "model_ref": payload["model_ref"],
        }

    env.call = call
    service = DispatchService(
        env, plugin._config, outcomes=True, change_outcomes=True, model_selection=True
    )
    receipt = await service.handle(request(), None)
    assert receipt["model_ref"] == request()["model_ref"]
    assert model_calls[0]["model_ref"] == request()["model_ref"]
    assert not [payload for name, payload in assistant.calls if name == "submit"]
    await service.handle(request(False), None)
    assert len(model_calls) == 1
    assert len([payload for name, payload in assistant.calls if name == "submit"]) == 1


@pytest.mark.asyncio
async def test_legacy_dispatch_refuses_model_field_before_effect(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    service = DispatchService(env, plugin._config)
    with pytest.raises(ServiceError) as error:
        await service.handle(request(), None)
    assert error.value.code == "bad_request"
    assert assistant.calls == []


@pytest.mark.asyncio
async def test_model_text_v3_wire_roundtrip_keeps_the_frozen_choice(
    tmp_path, monkeypatch
):
    import json
    from test_wire import FakeWebSocket
    from serafima_client_gateway.wire import MODELS_PROTOCOL, TextSession
    from harness_env import make_config

    plugin, env, assistant = build(tmp_path, monkeypatch)
    original = env.call
    calls = []
    service = DispatchService(
        env, plugin._config, outcomes=True, change_outcomes=True, model_selection=True
    )

    async def call(alias, payload, context):
        if alias == "self_dispatch":
            return await service.handle(payload, context)
        if alias == "assistant_model_submit":
            calls.append(payload)
            return {
                "conversation_id": payload["conversation_id"],
                "input_id": payload["input_id"],
                "turn_id": "turn-1",
                "accepted_seq": 1,
                "requested_mode": "queued",
                "effective_mode": "queued",
                "target_turn_id": None,
                "result": "queued",
                "model_ref": payload["model_ref"],
            }
        return await original(alias, payload, context)

    env.call = call
    await plugin.open()
    ws = FakeWebSocket([FakeWebSocket.frame(request())], env)
    try:
        await TextSession(
            ws, env, make_config(), "self_dispatch", "assistant_ensure", MODELS_PROTOCOL
        ).run()
        frames = [json.loads(frame) for frame in ws.sent]
        assert frames[0]["protocol"] == MODELS_PROTOCOL
        assert frames[-1]["ok"] is True
        assert frames[-1]["result"]["model_ref"] == request()["model_ref"]
        assert len(calls) == 1
    finally:
        await plugin.close()
        await env.cancel_spawned()
