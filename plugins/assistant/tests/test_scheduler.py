from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from serafima_plugin_api import JsonObject, ServiceError

from conftest import CONTEXT, Gate, ensure_submit, make_plugin, raw_connect, sc_payload
from serafima_assistant.replies import intent_sha256
from serafima_assistant.store import ConversationStore

pytestmark = pytest.mark.asyncio


def receipt_for(payload: JsonObject, handoff: str) -> JsonObject:
    return {
        "message_id": payload["message_id"],
        "handoff": handoff,
        "channel": "not_observed",
        "intent_sha256": intent_sha256(payload),
        "receipt_ref": f"fixture:{payload['message_id']}",
    }


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


async def open_plugin(tmp_path: Path, callers: dict | None = None, **config: int):
    plugin = make_plugin(state_dir(tmp_path), callers, overrides=config)
    await plugin.open()
    return plugin


async def wait_state(state: Path, turn_id: str, timeout: float = 2.0) -> str:
    async def poll() -> str:
        while True:
            conn = raw_connect(state)
            try:
                row = conn.execute(
                    "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
                ).fetchone()
            finally:
                conn.close()
            if row is not None and row[0] not in ("queued", "running"):
                return str(row[0])
            await asyncio.sleep(0.01)

    return await asyncio.wait_for(poll(), timeout)


async def raw_state(state: Path, turn_id: str) -> str:
    conn = raw_connect(state)
    try:
        row = conn.execute(
            "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()
        assert row is not None
        return str(row[0])
    finally:
        conn.close()


def context_gates(gates: dict[str, Gate]):
    async def caller(payload: JsonObject, context) -> JsonObject:
        gate = gates.get(str(payload["conversation_ref"]["conversation_id"]))
        if gate is not None:
            gate.entered.set()
            await gate.wait_release()
        return {"blocks": []}

    return caller


def failing_agent():
    async def caller(payload: JsonObject, context) -> JsonObject:
        raise ServiceError("agent_protocol_error", "плохой output", {})

    return caller


def recording_process(
    holder: list, calls: list[dict[str, str]], gates: dict[str, Gate] | None = None
):
    async def caller(payload: JsonObject, context) -> JsonObject:
        calls.append(
            {
                "conversation_id": str(payload["conversation_id"]),
                "turn_id": str(payload["turn_id"]),
            }
        )
        gate = (gates or {}).get(str(payload["conversation_id"]))
        if gate is not None:
            gate.entered.set()
            await gate.wait_release()
        return await holder[0].provides["assistant.process.v1"](payload, context)

    return caller


async def claim_external(state: Path, conversation_id: str, turn_id: str) -> str:
    store = ConversationStore(state, "assistant")
    try:
        return store.claim(conversation_id, turn_id, None, 2)
    finally:
        store.close()


async def test_two_conversations_run_parallel_third_waits_for_capacity(
    tmp_path: Path,
) -> None:
    gates = {"a": Gate(), "b": Gate(), "c": Gate()}
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates({}),
            "agent": failing_agent(),
            "process": recording_process(holder, calls, gates),
        },
    )
    holder.append(plugin)
    a = await ensure_submit(plugin, "a", "i1")
    b = await ensure_submit(plugin, "b", "i1")
    c = await ensure_submit(plugin, "c", "i1")
    run_task = asyncio.create_task(plugin.run())
    try:
        await asyncio.wait_for(gates["a"].entered.wait(), 2)
        await asyncio.wait_for(gates["b"].entered.wait(), 2)
        assert {item["conversation_id"] for item in calls} == {"a", "b"}
        assert await raw_state(state_dir(tmp_path), c) == "queued"
        gates["a"].release()
        await asyncio.wait_for(gates["c"].entered.wait(), 2)
        assert await wait_state(state_dir(tmp_path), a) == "failed"
        assert await raw_state(state_dir(tmp_path), b) == "queued"
    finally:
        gates["b"].release()
        gates["c"].release()
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_direct_process_on_full_capacity_fails_but_dispatcher_lives(
    tmp_path: Path,
) -> None:
    gates = {"a": Gate(), "b": Gate()}
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates(gates),
            "agent": failing_agent(),
            "process": recording_process(holder, calls),
        },
    )
    holder.append(plugin)
    a = await ensure_submit(plugin, "a", "i1")
    await ensure_submit(plugin, "b", "i1")
    c = await ensure_submit(plugin, "c", "i1")
    run_task = asyncio.create_task(plugin.run())
    try:
        await asyncio.wait_for(gates["a"].entered.wait(), 2)
        await asyncio.wait_for(gates["b"].entered.wait(), 2)
        assert await raw_state(state_dir(tmp_path), c) == "queued"
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.process.v1"](
                {"conversation_id": "c", "turn_id": c}, CONTEXT
            )
        assert exc.value.code == "assistant_capacity"
        assert exc.value.message == "достигнут предел активных разговоров: 2"
        await asyncio.sleep(0.05)
        assert not run_task.done()
        assert await raw_state(state_dir(tmp_path), c) == "queued"
        gates["a"].release()
        assert await wait_state(state_dir(tmp_path), a) == "failed"
        assert await wait_state(state_dir(tmp_path), c) == "failed"
    finally:
        gates["b"].release()
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_direct_process_on_foreign_running_fails_but_dispatcher_continues(
    tmp_path: Path,
) -> None:
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates({}),
            "agent": failing_agent(),
            "process": recording_process(holder, calls),
        },
    )
    holder.append(plugin)
    state = state_dir(tmp_path)
    a = await ensure_submit(plugin, "a", "i1")
    b1 = await ensure_submit(plugin, "b", "i1")
    b2 = await ensure_submit(plugin, "b", "i2")
    assert await claim_external(state, "b", b1) == "running"
    run_task = asyncio.create_task(plugin.run())
    try:
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.process.v1"](
                {"conversation_id": "b", "turn_id": b2}, CONTEXT
            )
        assert exc.value.code == "assistant_not_next"
        await asyncio.sleep(0.05)
        assert not run_task.done()
        assert await wait_state(state, a) == "failed"
        assert await raw_state(state, b1) == "running"
        assert await raw_state(state, b2) == "queued"
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_round_robin_fifo_between_conversations(tmp_path: Path) -> None:
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates({}),
            "agent": failing_agent(),
            "process": recording_process(holder, calls),
        },
        max_active_conversations=1,
    )
    holder.append(plugin)
    a1 = await ensure_submit(plugin, "a", "i1")
    b1 = await ensure_submit(plugin, "b", "i1")
    a2 = await ensure_submit(plugin, "a", "i2")
    b2 = await ensure_submit(plugin, "b", "i2")
    run_task = asyncio.create_task(plugin.run())
    try:
        for turn_id in (a1, b1, a2, b2):
            assert await wait_state(state_dir(tmp_path), turn_id) == "failed"
        assert [item["turn_id"] for item in calls] == [a1, b1, a2, b2]
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_interrupt_fifo_between_conversations(tmp_path: Path) -> None:
    gates = {"a": Gate(), "b": Gate()}
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates(gates),
            "agent": failing_agent(),
            "process": recording_process(holder, calls),
        },
        max_active_conversations=1,
    )
    holder.append(plugin)
    state = state_dir(tmp_path)
    a1 = await ensure_submit(plugin, "a", "i1")
    b1 = await ensure_submit(plugin, "b", "i1")
    run_task = asyncio.create_task(plugin.run())
    try:
        await asyncio.wait_for(gates["a"].entered.wait(), 2)
        i_a = str(
            (
                await plugin.provides["assistant.submit.v1"](
                    sc_payload("a", "f1", "срочно", "interrupt", a1), CONTEXT
                )
            )["turn_id"]
        )
        gates["a"].release()
        assert await wait_state(state, a1) == "cancelled"
        await asyncio.wait_for(gates["b"].entered.wait(), 2)
        i_b = str(
            (
                await plugin.provides["assistant.submit.v1"](
                    sc_payload("b", "f1", "срочно", "interrupt", b1), CONTEXT
                )
            )["turn_id"]
        )
        gates["b"].release()
        assert await wait_state(state, b1) == "cancelled"
        a2 = await ensure_submit(plugin, "a", "i2")
        b2 = await ensure_submit(plugin, "b", "i2")
        for turn_id in (i_a, i_b, a2, b2):
            assert await wait_state(state, turn_id) == "failed"
        assert [item["turn_id"] for item in calls] == [a1, b1, i_a, i_b, a2, b2]
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_cancel_before_first_child_never_dispatches(tmp_path: Path) -> None:
    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates({}),
            "agent": failing_agent(),
            "process": recording_process(holder, calls),
        },
    )
    holder.append(plugin)
    a1 = await ensure_submit(plugin, "a", "i1")
    result = await plugin.provides["assistant.cancel.v1"](
        {"conversation_id": "a", "turn_id": a1}, CONTEXT
    )
    assert result["state"] == "cancelled"
    a2 = await ensure_submit(plugin, "a", "i2")
    run_task = asyncio.create_task(plugin.run())
    try:
        assert await wait_state(state_dir(tmp_path), a2) == "failed"
        assert await raw_state(state_dir(tmp_path), a1) == "cancelled"
        assert [item["turn_id"] for item in calls] == [a2]
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_wake_after_terminal_commit_runs_next_turn(tmp_path: Path) -> None:
    gates = {"a": Gate()}
    holder: list = []
    calls: list[dict[str, str]] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    async def offer_caller(payload: JsonObject, context) -> JsonObject:
        return receipt_for(payload, "accepted")

    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates(gates),
            "agent": agent_caller,
            "process": recording_process(holder, calls),
            "delivery_offer": offer_caller,
        },
        max_active_conversations=1,
    )
    holder.append(plugin)
    a1 = await ensure_submit(plugin, "a", "i1")
    a2 = await ensure_submit(plugin, "a", "i2")
    run_task = asyncio.create_task(plugin.run())
    try:
        await asyncio.wait_for(gates["a"].entered.wait(), 2)
        assert await raw_state(state_dir(tmp_path), a2) == "queued"
        gates["a"].release()
        assert await wait_state(state_dir(tmp_path), a2) == "answered"
        assert [item["turn_id"] for item in calls] == [a1, a2]
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()


async def test_recovery_then_dispatcher_starts_minimal_conversation(
    tmp_path: Path,
) -> None:
    holder: list = []
    calls: list[dict[str, str]] = []
    state = state_dir(tmp_path)
    store = ConversationStore(state, "assistant")
    store.ensure("b")
    store.ensure("a")
    a_payload = sc_payload("a", "i1", "текст")
    b_payload = sc_payload("b", "i1", "текст")
    b2_payload = sc_payload("b", "i2", "текст")
    a1 = str(store.admit(a_payload)["turn_id"])
    b1 = str(store.admit(b_payload)["turn_id"])
    assert store.claim("b", b1, None, 1) == "running"
    b2 = str(store.admit(b2_payload)["turn_id"])
    store.close()

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    async def offer_caller(payload: JsonObject, context) -> JsonObject:
        return receipt_for(payload, "accepted")

    plugin = await open_plugin(
        tmp_path,
        {
            "context": context_gates({}),
            "agent": agent_caller,
            "process": recording_process(holder, calls),
            "delivery_offer": offer_caller,
        },
        max_active_conversations=1,
    )
    holder.append(plugin)
    run_task = asyncio.create_task(plugin.run())
    try:
        assert await wait_state(state, a1) == "answered"
        assert await wait_state(state, b1) == "interrupted"
        assert await wait_state(state, b2) == "answered"
        assert [item["turn_id"] for item in calls] == [a1, b2]
    finally:
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
        await plugin.close()
