import json

import pytest

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext

from harness_env import build


def get_request(turn_id: str = "turn-1") -> dict:
    return {
        "request_id": "req-1",
        "op": "get",
        "conversation_id": "c1",
        "turn_id": turn_id,
    }


def history_request(**over) -> dict:
    request = {
        "request_id": "req-2",
        "op": "history",
        "conversation_id": "c1",
        "before_seq": None,
        "limit": 10,
    }
    request.update(over)
    return request


def work_trigger(**over) -> dict:
    trigger = {
        "source_kind": "work_result",
        "event_id": "work:work_1:result_1",
        "accepted_result_ref": {
            "work_ref": {"work_id": "work_1", "provider_instance_id": "work"},
            "sha256": "a" * 64,
            "result_id": "result_1",
        },
        "goal": "Проверить репозиторий 🐈",
        "reply_to": {"route": "text:gateway-test", "destination": "c1"},
        "text_sha256": "b" * 64,
        "omitted_chars": 0,
    }
    trigger.update(over)
    return trigger


@pytest.mark.asyncio
async def test_get_projects_user_directly_without_history(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    try:
        entry = await plugin.provides["text.dispatch.v0"](
            get_request(), CallContext("run-1", "call-1", None)
        )
        assert entry["conversation_id"] == "c1"
        assert entry["turn_id"] == "turn-1"
        assert entry["accepted_seq"] == 1
        assert entry["trigger"] == {
            "kind": "user_input",
            "input_id": "in-1",
            "text": "привет",
        }
        assert entry["reply"] is None and entry["error"] is None
        assert [op for op, _ in assistant.calls] == ["ensure", "get"]
        assert plugin.requires["assistant_get"] == "assistant.get.v2"
        assert plugin.requires["assistant_history"] == "assistant.history.v2"
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["user_input", "work_result"])
async def test_get_answered_user_or_result(tmp_path, monkeypatch, source):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view(
        "c1",
        state="answered",
        reply_id="reply-1",
        text="ответ",
        handoff="accepted",
        execution_seq=2,
    )
    if source == "work_result":
        assistant.turn["trigger"] = work_trigger()
    await plugin.open()
    try:
        entry = await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert entry["reply"] == {
            "reply_id": "reply-1",
            "text": "ответ",
            "handoff": "accepted",
        }
        assert entry["state"] == "answered" and entry["execution_seq"] == 2
        if source == "work_result":
            trigger = entry["trigger"]
            assert set(trigger) == {"kind", "event_id", "accepted_result_ref", "goal"}
            assert trigger["kind"] == "work_result"
            assert trigger["goal"] == "Проверить репозиторий 🐈"
            expected = (
                '{"result_id":"result_1","sha256":"'
                + "a" * 64
                + '","work_ref":{"provider_instance_id":"work","work_id":"work_1"}}'
            )
            assert trigger["accepted_result_ref"] == expected
            assert (
                json.loads(expected) == assistant.turn["trigger"]["accepted_result_ref"]
            )
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_work_reference_encoding_preserves_utf8(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    trigger = work_trigger(event_id="работа:work_1:result_1")
    trigger["accepted_result_ref"]["work_ref"]["provider_instance_id"] = "работа"
    assistant.turn = assistant.turn_view("c1", trigger=trigger)
    await plugin.open()
    try:
        entry = await plugin.provides["text.dispatch.v0"](get_request(), None)
        encoded = entry["trigger"]["accepted_result_ref"]
        assert "работа" in encoded and "\\u" not in encoded
        assert json.loads(encoded) == trigger["accepted_result_ref"]
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code,expected", [("assistant_process_error", "failed"), ("timeout", "timeout")]
)
async def test_get_error_maps_code_without_details(
    tmp_path, monkeypatch, code, expected
):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view(
        "c1",
        state="failed",
        error={"code": code, "message": "Trace: secret", "details": {}},
    )
    await plugin.open()
    try:
        entry = await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert entry["reply"] is None
        assert entry["error"] == {
            "code": expected,
            "message": "ход завершился с ошибкой",
        }
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [64000, 64001])
async def test_get_reply_size_limit(tmp_path, monkeypatch, size):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view(
        "c1", state="answered", reply_id="reply-1", text="x" * size, handoff="accepted"
    )
    await plugin.open()
    try:
        entry = await plugin.provides["text.dispatch.v0"](get_request(), None)
        if size == 64000:
            assert entry["reply"]["text"] == "x" * size
        else:
            assert entry["reply"] is None
            assert entry["error"]["code"] == "entry_too_large"
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("over", [{"conversation_id": "c2"}, {"turn_id": "other"}])
async def test_get_rejects_mismatched_scope(tmp_path, monkeypatch, over):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view("c1")
    assistant.turn.update(over)
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert exc.value.code == "failed"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_get_missing_turn_does_not_fall_back_to_history(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.get_error = ServiceError("not_found", "private turn", {})
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert exc.value.code == "not_found"
        assert "private" not in exc.value.message
        assert [op for op, _ in assistant.calls] == ["ensure", "get"]
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [None, ""])
async def test_get_incomplete_reply_fails_closed(tmp_path, monkeypatch, text):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view("c1", reply_id="reply-1", text=text)
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](get_request(), None)
        assert exc.value.code == "failed"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_mixed_history_paginates_by_entry_seq(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    user = assistant.turn_view("c1", turn_id="turn-3", accepted_seq=3)
    reaction = assistant.turn_view(
        "c1", turn_id="turn-4", accepted_seq=4, trigger=work_trigger()
    )
    assistant.page = {
        "conversation_id": "c1",
        "entries": [user, reaction],
        "next_before_entry_seq": 3,
    }
    await plugin.open()
    try:
        handler = plugin.provides["text.dispatch.v0"]
        result = await handler(history_request(before_seq=5, limit=2), None)
        assert [item["accepted_seq"] for item in result["entries"]] == [3, 4]
        assert [item["trigger"]["kind"] for item in result["entries"]] == [
            "user_input",
            "work_result",
        ]
        assert result["next_before_seq"] == 3
        assistant.page = {
            "conversation_id": "c1",
            "entries": [assistant.turn_view("c1", accepted_seq=2)],
            "next_before_entry_seq": None,
        }
        older = await handler(
            history_request(before_seq=result["next_before_seq"], limit=2), None
        )
        assert [item["accepted_seq"] for item in older["entries"]] == [2]
        assert older["next_before_seq"] is None
        assert [payload for op, payload in assistant.calls if op == "history"] == [
            {"conversation_id": "c1", "before_entry_seq": 5, "limit": 2},
            {"conversation_id": "c1", "before_entry_seq": 3, "limit": 2},
        ]
    finally:
        await plugin.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault",
    [
        "order",
        "duplicate_turn",
        "foreign_entry",
        "foreign_page",
        "cursor",
        "empty_cursor",
        "limit",
        "before",
        "trigger",
        "ref",
        "event_id",
    ],
)
async def test_invalid_history_fails_closed(tmp_path, monkeypatch, fault):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    entries = [
        assistant.turn_view("c1", turn_id="turn-3", accepted_seq=3),
        assistant.turn_view(
            "c1", turn_id="turn-4", accepted_seq=4, trigger=work_trigger()
        ),
    ]
    page = {"conversation_id": "c1", "entries": entries, "next_before_entry_seq": 3}
    request = history_request(before_seq=5, limit=2)
    if fault == "order":
        entries.reverse()
    elif fault == "duplicate_turn":
        entries[1]["turn_id"] = entries[0]["turn_id"]
    elif fault == "foreign_entry":
        entries[1]["conversation_id"] = "c2"
    elif fault == "foreign_page":
        page["conversation_id"] = "c2"
    elif fault == "cursor":
        page["next_before_entry_seq"] = 4
    elif fault == "empty_cursor":
        page["entries"] = []
    elif fault == "limit":
        request["limit"] = 1
    elif fault == "before":
        request["before_seq"] = 4
    elif fault == "trigger":
        entries[1]["trigger"]["input_id"] = "invented"
    elif fault == "ref":
        entries[1]["trigger"]["accepted_result_ref"] = "work:result"
    else:
        entries[1]["trigger"]["event_id"] = "work:work_1:other"
    assistant.page = page
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](request, None)
        assert exc.value.code == "failed"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_history_bad_limit_bad_request(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.dispatch.v0"](history_request(limit=11), None)
        assert exc.value.code == "bad_request"
        assert assistant.calls == []
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_cancel_and_reconnect_keep_event_identity(tmp_path, monkeypatch):
    from serafima_client_gateway.wire import TextSession
    from test_wire import FakeWebSocket

    plugin, env, assistant = build(tmp_path, monkeypatch)
    assistant.turn = assistant.turn_view(
        "c1", trigger=work_trigger(), state="cancelled", cancel_requested=True
    )
    await plugin.open()
    try:
        request = {
            "request_id": "cancel",
            "op": "cancel",
            "conversation_id": "c1",
            "turn_id": "turn-1",
        }
        frames = [FakeWebSocket.frame(request), FakeWebSocket.frame(get_request())]
        first = FakeWebSocket(frames, env=env)
        await TextSession(
            first, env, plugin._config, "self_dispatch", "assistant_ensure"
        ).run()
        reconnect = FakeWebSocket([FakeWebSocket.frame(history_request())], env=env)
        await TextSession(
            reconnect, env, plugin._config, "self_dispatch", "assistant_ensure"
        ).run()
        results = [json.loads(frame) for frame in first.sent + reconnect.sent]
        cancel = next(frame for frame in results if frame.get("request_id") == "cancel")
        get = next(frame for frame in results if frame.get("request_id") == "req-1")
        history = next(frame for frame in results if frame.get("request_id") == "req-2")
        assert cancel["result"]["cancel_requested"] is True
        assert get["result"] == history["result"]["entries"][0]
        assert get["result"]["trigger"]["kind"] == "work_result"
        assert get["result"]["state"] == "cancelled"
        assert get["result"]["cancel_requested"] is True
        assert assistant.submit_count == 0
    finally:
        await plugin.close()
        await env.cancel_spawned()
