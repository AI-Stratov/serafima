from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from serafima_plugin_api import JsonObject, ServiceCaller, ServiceError

from conftest import (
    CONTEXT,
    RELEASE_RULE_BLOCK,
    Gate,
    ensure_submit,
    make_plugin,
    raw_count,
    sc_payload,
    stub_context,
)
from serafima_assistant.store import ConversationStore, SCTurnRow

pytestmark = pytest.mark.asyncio


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


async def open_plugin(tmp_path: Path, callers: dict | None = None):
    plugin = make_plugin(state_dir(tmp_path), callers)
    await plugin.open()
    return plugin


async def test_cancel_queued_and_terminal_states(tmp_path: Path) -> None:
    plugin = await open_plugin(tmp_path)
    state = state_dir(tmp_path)
    try:
        t1 = await ensure_submit(plugin, "a", "i1", "первый")
        t2 = await ensure_submit(plugin, "a", "i2", "второй")
        t3 = await ensure_submit(plugin, "a", "i3", "третий")
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": t2}, CONTEXT
        )
        assert result == {
            "conversation_id": "a",
            "turn_id": t2,
            "state": "cancelled",
            "cancel_requested": True,
        }
        store = ConversationStore(state, "assistant")
        r1 = store.get_turn("a", t1)
        r2 = store.get_turn("a", t2)
        r3 = store.get_turn("a", t3)
        store.close()
        assert r1 is not None and r2 is not None and r3 is not None
        assert r1.state == "queued"
        assert r1.body["cancel_requested"] is False
        assert r2.state == "cancelled"
        assert r2.body["cancel_requested"] is True
        assert r3.state == "queued"
        assert raw_count(state, "turns") == 3
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": t1}, CONTEXT
        )
        assert result["state"] == "cancelled"
        store = ConversationStore(state, "assistant")
        store.claim("a", t3, None, 2)
        store.finish(
            "a",
            t3,
            state="failed",
            error={"code": "x", "message": "y", "details": {}},
        )
        store.close()
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": t3}, CONTEXT
        )
        assert result == {
            "conversation_id": "a",
            "turn_id": t3,
            "state": "failed",
            "cancel_requested": False,
        }
    finally:
        await plugin.close()


async def test_cancel_running_gates_pipeline(tmp_path: Path) -> None:
    gate = Gate()
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        gate.entered.set()
        await gate.wait_release()
        return {
            "text": "поздний ответ",
            "appended_messages": [
                {"role": "assistant", "content": "поздний ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        task = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert result == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
            "cancel_requested": True,
        }
        gate.release()
        outcome = await task
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "cancelled"
        assert row.handoff == "none"
        assert row.body["cancel_requested"] is True
        assert row.body["reply"] is None
        assert row.body["output"] is None
        assert row.body["error"] is None
        assert len(agent_calls) == 1
    finally:
        await plugin.close()


async def test_process_running_turn_returns_state_without_pipeline(
    tmp_path: Path,
) -> None:
    async def fail_caller(payload: JsonObject, context) -> JsonObject:
        raise AssertionError("pipeline не должен запускаться")

    plugin = await open_plugin(tmp_path, {"context": fail_caller, "agent": fail_caller})
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        store = ConversationStore(state, "assistant")
        store.claim("a", turn_id, None, 2)
        store.close()
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert result["state"] == "running"
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        store = plugin._store
        assert store is not None
        row = store.get_turn("a", turn_id)
        assert row is not None
        assert row.state == "running"
        assert row.body["cancel_requested"] is True
        assert row.body["execution"] is None
        assert row.body["context_materialization"] is None
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


def ready_agent(calls: list[JsonObject]) -> ServiceCaller:
    async def caller(payload: JsonObject, context) -> JsonObject:
        calls.append(dict(payload))
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    return caller


async def test_process_retry_during_held_collect_returns_running(
    tmp_path: Path,
) -> None:
    gate = Gate()
    context_calls: list[JsonObject] = []
    agent_calls: list[JsonObject] = []

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        context_calls.append(dict(payload))
        if len(context_calls) == 1:
            gate.entered.set()
            await gate.wait_release()
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "agent": ready_agent(agent_calls)}
    )
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        owner = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        retry = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            ),
            2,
        )
        assert retry == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        gate.release()
        outcome = await asyncio.wait_for(owner, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "answered",
        }
        assert len(context_calls) == 1
        assert len(agent_calls) == 1
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_process_retry_during_held_agent_returns_running(
    tmp_path: Path,
) -> None:
    gate = Gate()
    context_calls: list[JsonObject] = []
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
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

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        context_calls.append(dict(payload))
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    plugin = await open_plugin(
        tmp_path,
        {"context": context_caller, "agent": agent_caller},
    )
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        owner = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        retry = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            ),
            2,
        )
        assert retry == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        gate.release()
        outcome = await asyncio.wait_for(owner, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "answered",
        }
        assert len(context_calls) == 1
        assert len(agent_calls) == 1
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_cancel_owner_event_survives_duplicate_process(
    tmp_path: Path,
) -> None:
    gate = Gate()
    stopped = asyncio.Event()
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        gate.entered.set()
        try:
            await gate.wait_release()
        except asyncio.CancelledError:
            stopped.set()
            raise
        return {
            "text": "поздний ответ",
            "appended_messages": [
                {"role": "assistant", "content": "поздний ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        owner = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        retry = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            ),
            2,
        )
        assert retry == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert result == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
            "cancel_requested": True,
        }
        outcome = await asyncio.wait_for(owner, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
        assert stopped.is_set()
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "cancelled"
        assert row.body["cancel_requested"] is True
        assert row.body["reply"] is None
        assert row.body["output"] is None
        assert len(agent_calls) == 1
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_interrupt_after_duplicate_stops_owner(tmp_path: Path) -> None:
    gate = Gate()
    stopped = asyncio.Event()

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        gate.entered.set()
        try:
            await gate.wait_release()
        except asyncio.CancelledError:
            stopped.set()
            raise
        return {
            "text": "поздний ответ",
            "appended_messages": [
                {"role": "assistant", "content": "поздний ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        owner = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        retry = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            ),
            2,
        )
        assert retry == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        receipt = await plugin.provides["assistant.submit.v1"](
            sc_payload("a", "f1", "срочно", "interrupt", turn_id), CONTEXT
        )
        assert receipt["result"] == "interrupt_requested"
        outcome = await asyncio.wait_for(owner, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
        assert stopped.is_set()
        store = ConversationStore(state, "assistant")
        target = store.get_turn("a", turn_id)
        followup = store.get_turn("a", str(receipt["turn_id"]))
        store.close()
        assert target is not None
        assert target.state == "cancelled"
        assert target.body["cancel_requested"] is True
        assert target.body["reply"] is None
        assert followup is not None
        assert followup.state == "queued"
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_concurrent_processes_on_different_conversations(
    tmp_path: Path,
) -> None:
    gates = {"a": Gate(), "b": Gate()}
    context_calls: list[str] = []

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        key = str(payload["conversation_ref"]["conversation_id"])
        context_calls.append(key)
        gates[key].entered.set()
        await gates[key].wait_release()
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "agent": ready_agent([])}
    )
    try:
        turn_a = await ensure_submit(plugin, "a", "i1")
        turn_b = await ensure_submit(plugin, "b", "i1")
        first = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_a}, CONTEXT
            )
        )
        second = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "b", "turn_id": turn_b}, CONTEXT
            )
        )
        await asyncio.gather(gates["a"].entered.wait(), gates["b"].entered.wait())
        retry_a = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_a}, CONTEXT
            ),
            2,
        )
        retry_b = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "b", "turn_id": turn_b}, CONTEXT
            ),
            2,
        )
        assert retry_a == {
            "conversation_id": "a",
            "turn_id": turn_a,
            "state": "running",
        }
        assert retry_b == {
            "conversation_id": "b",
            "turn_id": turn_b,
            "state": "running",
        }
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_a}, CONTEXT
        )
        outcome_a = await asyncio.wait_for(first, 2)
        assert outcome_a["state"] == "cancelled"
        gates["b"].release()
        outcome_b = await asyncio.wait_for(second, 2)
        assert outcome_b["state"] == "answered"
        assert sorted(context_calls) == ["a", "b"]
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_process_race_loser_returns_state_without_children(
    tmp_path: Path,
) -> None:
    context_calls: list[JsonObject] = []
    agent_calls: list[JsonObject] = []
    raced = False

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        context_calls.append(dict(payload))
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "agent": ready_agent(agent_calls)}
    )
    store = plugin._store
    assert store is not None
    original_get_turn = store.get_turn

    def racy_get_turn(conversation_id: str, turn_id: str) -> SCTurnRow | None:
        nonlocal raced
        found = original_get_turn(conversation_id, turn_id)
        if found is not None and found.state == "queued" and not raced:
            raced = True
            external = ConversationStore(state_dir(tmp_path), "assistant")
            try:
                assert external.claim(conversation_id, turn_id, None, 2) == "running"
            finally:
                external.close()
        return found

    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        store.get_turn = racy_get_turn  # type: ignore[method-assign]
        retry = await asyncio.wait_for(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            ),
            2,
        )
        assert raced
        assert retry == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "running",
        }
        assert context_calls == []
        assert agent_calls == []
        assert plugin._store_failure is None
        assert plugin._cancel_events == {}
    finally:
        await plugin.close()


async def test_cancel_during_held_agent_stops_child(tmp_path: Path) -> None:
    gate = Gate()
    stopped = asyncio.Event()
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        gate.entered.set()
        try:
            await gate.wait_release()
        except asyncio.CancelledError:
            stopped.set()
            raise
        return {
            "text": "поздний ответ",
            "appended_messages": [
                {"role": "assistant", "content": "поздний ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        task = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        outcome = await asyncio.wait_for(task, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
        assert stopped.is_set()
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "cancelled"
        assert row.handoff == "none"
        assert row.body["output"] is None
        assert row.body["reply"] is None
        assert row.body["error"] is None
        assert row.body["context_materialization"] is not None
        assert len(agent_calls) == 1
    finally:
        await plugin.close()


async def test_cancel_during_held_collect_stops_child(tmp_path: Path) -> None:
    gate = Gate()
    stopped = asyncio.Event()
    context_calls: list[JsonObject] = []

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        context_calls.append(dict(payload))
        gate.entered.set()
        try:
            await gate.wait_release()
        except asyncio.CancelledError:
            stopped.set()
            raise
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        raise AssertionError("agent не должен вызываться при отмене collect")

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        task = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        outcome = await asyncio.wait_for(task, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "cancelled",
        }
        assert stopped.is_set()
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "cancelled"
        assert row.body["output"] is None
        assert row.body["reply"] is None
        assert row.body["context_materialization"] is None
        assert len(context_calls) == 1
    finally:
        await plugin.close()


async def test_interrupt_during_held_agent_stops_target(tmp_path: Path) -> None:
    gate = Gate()
    stopped = asyncio.Event()

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        gate.entered.set()
        try:
            await gate.wait_release()
        except asyncio.CancelledError:
            stopped.set()
            raise
        return {
            "text": "поздний ответ",
            "appended_messages": [
                {"role": "assistant", "content": "поздний ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        target_id = await ensure_submit(plugin, "a", "i1")
        task = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": target_id}, CONTEXT
            )
        )
        await gate.entered.wait()
        receipt = await plugin.provides["assistant.submit.v1"](
            sc_payload("a", "i4", "Задача a4", "interrupt", target_id), CONTEXT
        )
        assert receipt["result"] == "interrupt_requested"
        outcome = await asyncio.wait_for(task, 2)
        assert outcome == {
            "conversation_id": "a",
            "turn_id": target_id,
            "state": "cancelled",
        }
        assert stopped.is_set()
        followup = await plugin.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": receipt["turn_id"]}, CONTEXT
        )
        assert followup["state"] == "queued"
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", target_id)
        store.close()
        assert row is not None
        assert row.state == "cancelled"
        assert row.body["cancel_requested"] is True
        assert row.body["reply"] is None
    finally:
        await plugin.close()


async def test_process_guards_order_unknown_and_terminal(tmp_path: Path) -> None:
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        t1 = await ensure_submit(plugin, "a", "i1")
        t2 = await ensure_submit(plugin, "a", "i2")
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": t2}, CONTEXT
            )
        assert exc.value.code == "assistant_not_next"
        assert agent_calls == []
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": "missing"}, CONTEXT
            )
        assert exc.value.code == "not_found"
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": t1}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": t1,
            "state": "answered",
        }
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": t1}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": t1,
            "state": "answered",
        }
        assert len(agent_calls) == 1
        result = await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "a", "turn_id": t1}, CONTEXT
        )
        assert result == {
            "conversation_id": "a",
            "turn_id": t1,
            "state": "answered",
            "cancel_requested": False,
        }
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", t1)
        store.close()
        assert row is not None
        assert row.state == "answered"
        assert row.handoff == "pending"
        assert row.body["cancel_requested"] is False
    finally:
        await plugin.close()
