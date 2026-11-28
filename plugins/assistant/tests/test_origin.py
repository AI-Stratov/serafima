from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

import pytest
from serafima_plugin_api import JsonObject, ServiceError

from conftest import (
    CONFIG,
    CONTEXT,
    TARGET,
    EnvStub,
    Gate,
    ensure_submit,
    event_payload,
    make_plugin,
    stub_context,
    work_stub,
)
from serafima_assistant import triggers
from serafima_assistant.context import SOURCE_PROMPT
from serafima_assistant.plugin import (
    AssistantPlugin,
    create_ar_origin,
    create_chat,
    create_chat_v1,
)
from serafima_assistant.store import ConversationStore

pytestmark = pytest.mark.asyncio

NO_OMISSION = "\n\nКонтекст разговора: опущенных исполнений нет."
BASIS_KEYS = {
    "conversation_id",
    "turn_id",
    "execution_seq",
    "context_revision",
    "input_sha256",
    "source_prompt",
    "limits",
    "sources",
    "omitted_execution_range",
    "basis_sha256",
}
EXPECTED_PREPARED = [
    {"role": "system", "content": SOURCE_PROMPT + NO_OMISSION},
    {"role": "user", "content": "текст"},
]


def never(name: str):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        raise AssertionError(f"{name} не должен вызываться")

    return caller


def recording_agent(records: list[JsonObject]):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        records.append(dict(payload))
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    return caller


def plugin_at(state_dir: Path, records: list[JsonObject]) -> AssistantPlugin:
    return create_ar_origin(
        dict(CONFIG),
        EnvStub(
            state_dir,
            {
                "agent": recording_agent(records),
                "reaction_agent": never("reaction_agent"),
                "context": stub_context([]),
                "accepted_result": work_stub([]),
            },
        ),
    )


def expected_origin(turn_id: str) -> JsonObject:
    return {
        "kind": "conversation",
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "a",
        },
        "turn_id": turn_id,
        "reply_to": dict(TARGET),
    }


async def read_origin(plugin: object, conversation_id: str, turn_id: str) -> JsonObject:
    return cast(
        JsonObject,
        await plugin.provides["assistant.origin.read.v0"](  # type: ignore[attr-defined]
            {"conversation_id": conversation_id, "turn_id": turn_id}, CONTEXT
        ),
    )


async def test_origin_read_user_turn_exact_form(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        view = await read_origin(plugin, "a", turn_id)
        assert view == {
            "origin": expected_origin(turn_id),
            "state": "queued",
            "cancel_requested": False,
        }
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome["state"] == "answered"
        assert await read_origin(plugin, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "answered",
            "cancel_requested": False,
        }
    finally:
        await plugin.close()


async def test_origin_read_cancel_requested_after_queued_cancel(
    tmp_path: Path,
) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert await read_origin(plugin, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "cancelled",
            "cancel_requested": True,
        }
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome["state"] == "cancelled"
        assert records == []
    finally:
        await plugin.close()


async def test_origin_read_cancel_requested_for_running_turn(tmp_path: Path) -> None:
    gate = Gate()

    async def gated_agent(payload: JsonObject, context: object) -> JsonObject:
        gate.entered.set()
        await gate.wait_release()
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = create_ar_origin(
        dict(CONFIG),
        EnvStub(
            tmp_path / "state",
            {
                "agent": gated_agent,
                "reaction_agent": never("reaction_agent"),
                "context": stub_context([]),
                "accepted_result": work_stub([]),
            },
        ),
    )
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        task = asyncio.ensure_future(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await asyncio.wait_for(gate.entered.wait(), 2)
        assert await read_origin(plugin, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "running",
            "cancel_requested": False,
        }
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert await read_origin(plugin, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "running",
            "cancel_requested": True,
        }
        gate.release()
        assert await task == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
    finally:
        await plugin.close()


async def test_origin_read_rejects_work_result_turn(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        await plugin.provides["assistant.conversation.ensure.v1"](
            {"conversation_id": "a"}, CONTEXT
        )
        receipt = await plugin.provides["assistant.result.accept.v1"](
            event_payload(), CONTEXT
        )
        with pytest.raises(ServiceError) as exc:
            await read_origin(plugin, "a", str(receipt["turn_id"]))
        assert exc.value.code == "origin_unavailable"
        assert exc.value.details == {}
    finally:
        await plugin.close()


async def test_origin_read_unknown_and_foreign_turns(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        await ensure_submit(plugin, "b", "j1")
        with pytest.raises(ServiceError) as exc:
            await read_origin(plugin, "a", "missing")
        assert exc.value.code == "not_found"
        assert exc.value.details == {}
        with pytest.raises(ServiceError) as exc:
            await read_origin(plugin, "missing", turn_id)
        assert exc.value.code == "conversation_not_found"
        with pytest.raises(ServiceError) as exc:
            await read_origin(plugin, "b", turn_id)
        assert exc.value.code == "turn_mismatch"
        assert exc.value.details == {}
    finally:
        await plugin.close()


async def test_origin_read_bad_input(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.origin.read.v0"](
                {"conversation_id": "a"}, CONTEXT
            )
        assert exc.value.code == "bad_request"
    finally:
        await plugin.close()


def test_create_ar_origin_factory_surface(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    origin = plugin_at(tmp_path / "origin", records)
    base = make_plugin(tmp_path / "base", {})
    assert "assistant.origin.read.v0" in origin.provides
    assert set(origin.provides) == {*base.provides, "assistant.origin.read.v0"}
    assert base.requires["agent"] == "agent.execute.v0"
    assert origin.requires["agent"] == "agent.execute.v1"
    assert origin.requires["reaction_agent"] == "agent.execute.v0"
    assert {key: value for key, value in origin.requires.items() if key != "agent"} == {
        key: value for key, value in base.requires.items() if key != "agent"
    }


async def test_user_turn_agent_v1_receives_exact_origin(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "state", records)
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome["state"] == "answered"
        stored = cast(ConversationStore, plugin._store).get_turn("a", turn_id)
        assert stored is not None
        materialization = cast(JsonObject, stored.body["context_materialization"])
        assert materialization["prepared_messages"] == EXPECTED_PREPARED
        assert materialization == {
            "blocks": [],
            "used_source_turn_ids": [],
            "prepared_messages": EXPECTED_PREPARED,
            "prepared_sha256": triggers.sha256_hex(
                triggers.canonical_list_bytes(EXPECTED_PREPARED)
            ),
        }
        basis = cast(JsonObject, stored.body["context_basis"])
        assert set(basis) == BASIS_KEYS
        assert records == [
            {
                "messages": EXPECTED_PREPARED,
                "invocation_context": expected_origin(turn_id),
            }
        ]
        assert await read_origin(plugin, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "answered",
            "cancel_requested": False,
        }
    finally:
        await plugin.close()


async def test_user_turn_basis_matches_create_ar(tmp_path: Path) -> None:
    origin_records: list[JsonObject] = []
    plugin = plugin_at(tmp_path / "origin", origin_records)
    await plugin.open()
    try:
        origin_turn = await ensure_submit(plugin)
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": origin_turn}, CONTEXT
        )
        assert outcome["state"] == "answered"
        origin_row = cast(ConversationStore, plugin._store).get_turn("a", origin_turn)
    finally:
        await plugin.close()
    assert origin_row is not None
    base_records: list[JsonObject] = []
    base = make_plugin(
        tmp_path / "base",
        {
            "agent": recording_agent(base_records),
            "reaction_agent": never("reaction_agent"),
            "context": stub_context([]),
            "accepted_result": work_stub([]),
        },
    )
    await base.open()
    try:
        base_turn = await ensure_submit(base)
        outcome = await base.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": base_turn}, CONTEXT
        )
        assert outcome["state"] == "answered"
        base_row = cast(ConversationStore, base._store).get_turn("a", base_turn)
    finally:
        await base.close()
    assert base_row is not None
    origin_basis = cast(JsonObject, origin_row.body["context_basis"])
    base_basis = cast(JsonObject, base_row.body["context_basis"])
    strip = ("turn_id", "basis_sha256")
    assert {k: v for k, v in origin_basis.items() if k not in strip} == {
        k: v for k, v in base_basis.items() if k not in strip
    }
    assert (
        origin_row.body["context_materialization"]
        == base_row.body["context_materialization"]
    )
    assert triggers.group_sha256(origin_row) == triggers.group_sha256(base_row)
    assert origin_row.body["reply"]["text"] == base_row.body["reply"]["text"]


async def test_recovery_keeps_origin_and_does_not_replay(tmp_path: Path) -> None:
    state = tmp_path / "state"
    records: list[JsonObject] = []
    plugin = plugin_at(state, records)
    await plugin.open()
    turn_id = await ensure_submit(plugin)
    assert cast(ConversationStore, plugin._store).claim("a", turn_id, None, 2) == (
        "running"
    )
    await plugin.close()
    fresh_records: list[JsonObject] = []
    fresh = plugin_at(state, fresh_records)
    await fresh.open()
    try:
        assert await read_origin(fresh, "a", turn_id) == {
            "origin": expected_origin(turn_id),
            "state": "interrupted",
            "cancel_requested": False,
        }
        outcome = await fresh.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "interrupted",
        }
        assert fresh_records == []
    finally:
        await fresh.close()


def test_create_chat_v1_factory_surface(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    services = {
        "agent": recording_agent(records),
        "context": stub_context([]),
    }
    chat_v1 = create_chat_v1(dict(CONFIG), EnvStub(tmp_path / "v1", services))
    chat_v0 = create_chat(dict(CONFIG), EnvStub(tmp_path / "v0", services))
    assert set(chat_v1.provides) == set(chat_v0.provides)
    assert chat_v0.requires["agent"] == "agent.execute.v0"
    assert chat_v1.requires["agent"] == "agent.execute.v1"
    assert {k: v for k, v in chat_v1.requires.items() if k != "agent"} == {
        k: v for k, v in chat_v0.requires.items() if k != "agent"
    }


async def test_create_chat_v1_passes_origin_to_agent_v1(tmp_path: Path) -> None:
    records: list[JsonObject] = []
    plugin = create_chat_v1(
        dict(CONFIG),
        EnvStub(
            tmp_path / "chat-v1-state",
            {
                "agent": recording_agent(records),
                "context": stub_context([]),
            },
        ),
    )
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin)
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome["state"] == "answered"
        assert records == [
            {
                "messages": EXPECTED_PREPARED,
                "invocation_context": expected_origin(turn_id),
            }
        ]
    finally:
        await plugin.close()
