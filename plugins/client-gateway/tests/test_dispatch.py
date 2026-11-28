import pytest

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext

from harness_env import build


def submit_request(**over) -> dict:
    request = {
        "request_id": "req-1",
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "in-1",
        "text": "привет",
        "mode": "queued",
    }
    request.update(over)
    return request


@pytest.mark.asyncio
async def test_dispatch_submit_queued(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    try:
        receipt = await plugin.provides["text.dispatch.v0"](
            submit_request(), CallContext("run-1", "call-1", None)
        )
        assert receipt["conversation_id"] == "c1"
        assert receipt["result"] == "queued"
        calls = dict(assistant.calls)
        assert ("ensure", {"conversation_id": "c1"}) in assistant.calls
        submit_payload = calls["submit"]
        assert submit_payload["source_ref"] == "text:gateway-test:c1:in-1"
        assert submit_payload["reply_to"] == {
            "route": "text:gateway-test",
            "destination": "c1",
        }
        assert submit_payload["mode"] == "queued"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_submit_interrupt_with_target(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    try:
        receipt = await plugin.provides["text.dispatch.v0"](
            submit_request(mode="interrupt", target_turn_id="turn-9"), None
        )
        assert receipt["result"] == "interrupt_requested"
        submit_payload = dict(assistant.calls)["submit"]
        assert submit_payload["target_turn_id"] == "turn-9"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_foreign_conversation_refused_before_calls(
    tmp_path, monkeypatch
):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](
                submit_request(conversation_id="c-foreign"), None
            )
        assert exc.value.code == "not_found"
        assert exc.value.details == {}
        assert assistant.calls == []
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_scope_error_carries_no_source_details(tmp_path, monkeypatch):
    from serafima_plugin_api import ServiceError as SE

    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.submit_error = SE(
        "target_mismatch", "ход turn-9 в разговоре c-secret", {}
    )
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](submit_request(), None)
        assert exc.value.code == "not_found"
        assert "c-secret" not in exc.value.message
        assert exc.value.details == {}
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_error_mapping(tmp_path, monkeypatch):
    from serafima_plugin_api import ServiceError as SE

    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    handler = plugin.provides["text.dispatch.v0"]
    cases = [
        ("input_id_conflict", "input_id_conflict"),
        ("runtime_stopping", "stopping"),
        ("conversation_not_found", "not_found"),
        ("assistant_store_error", "failed"),
        ("bad_request", "bad_request"),
        ("not_ready", "not_ready"),
        ("timeout", "timeout"),
        ("unavailable", "unavailable"),
    ]
    try:
        passthrough = {
            "bad_request",
            "input_id_conflict",
            "not_ready",
            "timeout",
            "unavailable",
        }
        for assistant_code, text_code in cases:
            assistant.submit_error = SE(assistant_code, "assistant detail", {})
            with pytest.raises(ServiceError) as exc:
                await handler(submit_request(), None)
            assert exc.value.code == text_code, assistant_code
            if text_code not in passthrough:
                assert exc.value.message != "assistant detail"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_closing_gives_stopping(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    await plugin.close()
    with pytest.raises(ServiceError) as exc:
        await plugin.provides["text.dispatch.v0"](submit_request(), None)
    assert exc.value.code == "stopping"
    assert assistant.calls == []


@pytest.mark.asyncio
async def test_dispatch_bad_request_shapes(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    handler = plugin.provides["text.dispatch.v0"]
    try:
        for bad in [
            {"request_id": "r", "op": "unknown", "conversation_id": "c1"},
            {"request_id": "r", "op": "submit", "conversation_id": "c1", "text": "x"},
            submit_request(text="x" * 8001),
            submit_request(extra_field=1),
            {"request_id": "r"},
            {},
        ]:
            with pytest.raises(ServiceError) as exc:
                await handler(bad, None)
            assert exc.value.code == "bad_request", bad
        assert assistant.calls == []
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_dispatch_ensure_idempotent_per_call(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    handler = plugin.provides["text.dispatch.v0"]
    try:
        await handler(submit_request(), None)
        await handler(submit_request(request_id="req-2", input_id="in-2"), None)
        assert assistant.ensure_count == 2
    finally:
        await plugin.close()
