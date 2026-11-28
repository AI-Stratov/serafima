from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

import pytest
from serafima_plugin_api import JsonObject, ServiceError

from conftest import (
    TARGET,
    CONTEXT,
    ensure_submit,
    make_plugin,
    raw_connect,
    stub_agent,
    stub_context,
)
from serafima_assistant.replies import intent_sha256
from serafima_assistant.store import ConversationStore, sc_reply_id

pytestmark = pytest.mark.asyncio


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


async def open_plugin(tmp_path: Path, callers: dict | None = None):
    plugin = make_plugin(state_dir(tmp_path), callers)
    await plugin.open()
    return plugin


def receipt_for(payload: JsonObject, handoff: str) -> JsonObject:
    return {
        "message_id": payload["message_id"],
        "handoff": handoff,
        "channel": "not_observed",
        "intent_sha256": intent_sha256(payload),
        "receipt_ref": f"fixture:{payload['message_id']}",
    }


async def test_reply_id_uses_store_sc_reply_id() -> None:
    assert sc_reply_id("assistant", "a", "t1") == "assistant:a:t1:reply"


async def test_success_answers_with_pending_handoff_and_reply(tmp_path: Path) -> None:
    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": stub_agent("готово")}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "answered",
        }
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "answered"
        assert row.handoff == "pending"
        assert row.body["reply"] == {
            "id": sc_reply_id("assistant", "a", turn_id),
            "text": "готово",
        }
        assert row.body["output"] is not None
        assert row.body["error"] is None
        assert row.body["receipt"] is None
        assert row.body["delivery_error"] is None
        assert row.body["execution"] == {"run_id": "run-1", "call_id": "call-1"}
        materialization = cast("JsonObject", row.body["context_materialization"])
        prepared = cast("list[JsonObject]", materialization["prepared_messages"])
        assert prepared[0]["role"] == "system"
        final_user = cast(JsonObject, prepared[-1])
        assert final_user["role"] == "user"
        assert "Релиз nimbus-web подтверждай по deploy-prod" in cast(
            str, final_user["content"]
        )
        view = await plugin.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert view["turn_id"] == turn_id
        assert view["state"] == "answered"
        assert view["handoff"] == "pending"
        assert view["reply_id"] == sc_reply_id("assistant", "a", turn_id)
        assert view["text"] == "готово"
    finally:
        await plugin.close()


async def test_failed_turn_keeps_diagnostics_without_reply(tmp_path: Path) -> None:
    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        raise ServiceError("agent_protocol_error", "плохой output", {"step": 2})

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "failed",
        }
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "failed"
        assert row.handoff == "none"
        assert row.body["error"] == {
            "code": "agent_protocol_error",
            "message": "плохой output",
            "details": {"step": 2},
        }
        assert row.body["reply"] is None
        assert row.body["output"] is None
        assert row.body["context_materialization"] is not None
    finally:
        await plugin.close()


async def test_delivery_pass_offers_pending_once_and_accepts(tmp_path: Path) -> None:
    offers: list[JsonObject] = []
    lookups: list[JsonObject] = []

    async def offer_caller(payload: JsonObject, context) -> JsonObject:
        offers.append(dict(payload))
        return receipt_for(payload, "accepted")

    async def lookup_caller(payload: JsonObject, context) -> JsonObject:
        lookups.append(dict(payload))
        raise AssertionError("lookup не нужен при подтверждённом offer")

    plugin = await open_plugin(
        tmp_path,
        {
            "context": stub_context(),
            "agent": stub_agent("готово"),
            "delivery_offer": offer_caller,
            "delivery_lookup": lookup_caller,
        },
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert await plugin._delivery_pass() is True
        assert await plugin._delivery_pass() is False
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.handoff == "accepted"
        assert row.body["delivery_error"] is None
        assert cast(JsonObject, row.body["receipt"])["handoff"] == "accepted"
        assert offers == [
            {
                "message_id": sc_reply_id("assistant", "a", turn_id),
                "target": dict(TARGET),
                "text": "готово",
            }
        ]
        assert lookups == []
    finally:
        await plugin.close()


async def test_delivery_caps_unknown_then_lookup_then_offer(tmp_path: Path) -> None:
    offers: list[JsonObject] = []
    lookups: list[JsonObject] = []

    async def offer_caller(payload: JsonObject, context) -> JsonObject:
        offers.append(dict(payload))
        if len(offers) == 1:
            return receipt_for(payload, "unknown")
        return receipt_for(payload, "accepted")

    async def lookup_caller(payload: JsonObject, context) -> JsonObject:
        lookups.append(dict(payload))
        return {
            "message_id": payload["message_id"],
            "lookup": "not_found",
            "receipt": None,
        }

    plugin = await open_plugin(
        tmp_path,
        {
            "context": stub_context(),
            "agent": stub_agent("готово"),
            "delivery_offer": offer_caller,
            "delivery_lookup": lookup_caller,
        },
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert await plugin._delivery_pass() is True
        assert await plugin._delivery_pass() is False
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.handoff == "accepted"
        assert len(offers) == 2
        assert lookups == [{"message_id": sc_reply_id("assistant", "a", turn_id)}]
    finally:
        await plugin.close()


async def test_delivery_wakes_on_answer_without_restart(tmp_path: Path) -> None:
    holder: list = []

    async def offer_caller(payload: JsonObject, context) -> JsonObject:
        return receipt_for(payload, "accepted")

    async def lookup_caller(payload: JsonObject, context) -> JsonObject:
        return {
            "message_id": payload["message_id"],
            "lookup": "not_found",
            "receipt": None,
        }

    async def process_caller(payload: JsonObject, ctx) -> JsonObject:
        return await holder[0].provides["assistant.process.v1"](payload, ctx)

    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "context": stub_context(),
            "agent": stub_agent("готово"),
            "process": process_caller,
            "delivery_offer": offer_caller,
            "delivery_lookup": lookup_caller,
        },
    )
    holder.append(plugin)
    await plugin.open()
    run_task = asyncio.create_task(plugin.run())
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        deadline = asyncio.get_running_loop().time() + 2
        found: tuple[str, str] | None = None
        while asyncio.get_running_loop().time() < deadline:
            conn = raw_connect(state_dir(tmp_path))
            try:
                row = conn.execute(
                    "SELECT state, handoff FROM turns WHERE turn_id = ?", (turn_id,)
                ).fetchone()
            finally:
                conn.close()
            assert row is not None
            found = (str(row[0]), str(row[1]))
            if found == ("answered", "accepted"):
                break
            await asyncio.sleep(0.01)
        assert found == ("answered", "accepted"), found
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()
