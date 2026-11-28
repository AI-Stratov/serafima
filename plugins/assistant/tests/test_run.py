from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from conftest import (
    CONTEXT,
    RELEASE_RULE_BLOCK,
    Gate,
    ensure_submit,
    make_plugin,
    stub_context,
)
from serafima_assistant.store import ConversationStore, StoreError

pytestmark = pytest.mark.asyncio


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


async def open_plugin(tmp_path: Path, callers: dict | None = None):
    plugin = make_plugin(state_dir(tmp_path), callers)
    await plugin.open()
    return plugin


def receipt_for(payload: JsonObject, handoff: str) -> JsonObject:
    import hashlib

    return {
        "message_id": payload["message_id"],
        "handoff": handoff,
        "channel": "not_observed",
        "intent_sha256": hashlib.sha256(canonical_json(payload).encode()).hexdigest(),
        "receipt_ref": f"fixture:{payload['message_id']}",
    }


async def test_drain_parks_workers_until_cancel(tmp_path: Path) -> None:
    called = asyncio.Event()

    async def process_caller(stub_payload: JsonObject, stub_context) -> JsonObject:
        called.set()
        raise ServiceError("runtime_stopping", "runtime останавливается", {})

    plugin = await open_plugin(tmp_path, {"process": process_caller})
    try:
        await ensure_submit(plugin, "a", "i1")
        run_task = asyncio.create_task(plugin.run())
        await asyncio.wait_for(called.wait(), 2)
        await asyncio.sleep(0.05)
        assert not run_task.done()
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
    finally:
        await plugin.close()


async def test_child_runtime_stopping_interrupts_turn(tmp_path: Path) -> None:
    context_calls: list[JsonObject] = []
    agent_calls: list[JsonObject] = []
    process_errors: list[ServiceError] = []
    process_done = asyncio.Event()

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        context_calls.append(dict(payload))
        raise ServiceError("runtime_stopping", "runtime останавливается", {})

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        raise AssertionError("agent не должен вызываться после отказа context")

    async def process_caller(
        process_payload: JsonObject, process_context
    ) -> JsonObject:
        try:
            return await plugin.provides["assistant.process.v1"](
                process_payload, process_context
            )
        except ServiceError as exc:
            process_errors.append(exc)
            raise
        finally:
            process_done.set()

    plugin = await open_plugin(
        tmp_path,
        {"context": context_caller, "agent": agent_caller, "process": process_caller},
    )
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        run_task = asyncio.create_task(plugin.run())
        await asyncio.wait_for(process_done.wait(), 2)
        assert len(process_errors) == 1
        assert process_errors[0].code == "runtime_stopping"
        await asyncio.sleep(0.05)
        assert not run_task.done()
        assert agent_calls == []
        view = await plugin.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert view["state"] == "interrupted"
        assert view["handoff"] == "none"
        assert view["reply_id"] is None
        assert view["error"] == {
            "code": "runtime_stopping",
            "message": "runtime останавливается",
            "details": {},
        }
        page = await plugin.provides["assistant.history.v2"](
            {"conversation_id": "a", "before_entry_seq": None, "limit": 10}, CONTEXT
        )
        assert page["entries"][0]["state"] == "interrupted"
        assert page["entries"][0]["error"] == view["error"]
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
    finally:
        await plugin.close()

    reopen_calls: list[str] = []

    async def reopen_context(reopen_payload: JsonObject, reopen_context) -> JsonObject:
        reopen_calls.append("context")
        return {"blocks": [dict(RELEASE_RULE_BLOCK)]}

    async def reopen_agent(reopen_payload: JsonObject, reopen_context) -> JsonObject:
        reopen_calls.append("agent")
        raise AssertionError("повторное исполнение запрещено")

    reopened = make_plugin(
        state_dir(tmp_path), {"context": reopen_context, "agent": reopen_agent}
    )
    await reopened.open()
    try:
        run_task = asyncio.create_task(reopened.run())
        await asyncio.sleep(0.05)
        assert reopen_calls == []
        outcome = await reopened.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert outcome == {
            "conversation_id": "a",
            "turn_id": turn_id,
            "state": "interrupted",
        }
        assert reopen_calls == []
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
    finally:
        await reopened.close()


async def test_child_stopping_parks_generation_worker(tmp_path: Path) -> None:
    process_calls: list[JsonObject] = []

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        raise ServiceError("runtime_stopping", "runtime останавливается", {})

    async def process_caller(
        process_payload: JsonObject, process_context
    ) -> JsonObject:
        process_calls.append(dict(process_payload))
        return await plugin.provides["assistant.process.v1"](
            process_payload, process_context
        )

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "process": process_caller}
    )
    try:
        t1 = await ensure_submit(plugin, "a", "i1")
        t2 = await ensure_submit(plugin, "a", "i2")
        run_task = asyncio.create_task(plugin.run())
        await asyncio.sleep(0.1)
        assert not run_task.done()
        assert [call["turn_id"] for call in process_calls] == [t1]
        store = ConversationStore(state_dir(tmp_path), "assistant")
        row2 = store.get_turn("a", t2)
        store.close()
        assert row2 is not None
        assert row2.state == "queued"
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
    finally:
        await plugin.close()


async def test_agent_runtime_stopping_interrupts_turn(tmp_path: Path) -> None:
    agent_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        raise ServiceError("runtime_stopping", "runtime останавливается", {})

    plugin = await open_plugin(
        tmp_path, {"context": stub_context(), "agent": agent_caller}
    )
    state = state_dir(tmp_path)
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        with pytest.raises(ServiceError) as raised:
            await plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
        assert raised.value.code == "runtime_stopping"
        assert raised.value.message == "runtime останавливается"
        assert raised.value.details == {}
        view = await plugin.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
        )
        assert view["state"] == "interrupted"
        assert view["reply_id"] is None
        assert view["error"] == {
            "code": "runtime_stopping",
            "message": "runtime останавливается",
            "details": {},
        }
        store = ConversationStore(state, "assistant")
        row = store.get_turn("a", turn_id)
        store.close()
        assert row is not None
        assert row.state == "interrupted"
        assert row.handoff == "none"
        assert row.body["cancel_requested"] is False
        assert row.body["reply"] is None
        assert row.body["output"] is None
        assert row.body["error"] == {
            "code": "runtime_stopping",
            "message": "runtime останавливается",
            "details": {},
        }
        assert len(agent_calls) == 1
    finally:
        await plugin.close()


async def test_cancel_beats_child_runtime_stopping(tmp_path: Path) -> None:
    gate = Gate()

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        gate.entered.set()
        await gate.wait_release()
        raise ServiceError("runtime_stopping", "runtime останавливается", {})

    plugin = await open_plugin(tmp_path, {"context": context_caller})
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
        assert row.body["cancel_requested"] is True
        assert row.body["error"] is None
        assert row.body["reply"] is None
    finally:
        await plugin.close()


async def test_context_unavailable_still_fails_turn(tmp_path: Path) -> None:
    agent_calls: list[JsonObject] = []

    async def context_caller(payload: JsonObject, context) -> JsonObject:
        raise ServiceError("context_unavailable", "нет контекста", {})

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        raise AssertionError("agent не должен вызываться после отказа context")

    plugin = await open_plugin(
        tmp_path, {"context": context_caller, "agent": agent_caller}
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
        assert row.body["error"] == {
            "code": "context_unavailable",
            "message": "нет контекста",
            "details": {},
        }
        assert agent_calls == []
    finally:
        await plugin.close()


async def test_external_answer_wakes_generation_worker(tmp_path: Path) -> None:
    gate = Gate()
    first_call = asyncio.Event()
    worker_process_done = asyncio.Event()

    async def agent_caller(agent_payload: JsonObject, agent_context) -> JsonObject:
        first_call.set()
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

    async def process_caller(
        process_payload: JsonObject, process_context
    ) -> JsonObject:
        result = await plugin.provides["assistant.process.v1"](
            process_payload, process_context
        )
        worker_process_done.set()
        return result

    async def offer_caller(offer_payload: JsonObject, offer_context) -> JsonObject:
        return receipt_for(offer_payload, "accepted")

    async def lookup_caller(lookup_payload: JsonObject, lookup_context) -> JsonObject:
        return {
            "message_id": lookup_payload["message_id"],
            "receipt": None,
            "lookup": "not_found",
        }

    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "context": stub_context(),
            "agent": agent_caller,
            "process": process_caller,
            "delivery_offer": offer_caller,
            "delivery_lookup": lookup_caller,
        },
    )
    await plugin.open()
    try:
        t1 = await ensure_submit(plugin, "a", "i1")
        t2 = await ensure_submit(plugin, "a", "i2")
        external = asyncio.create_task(
            plugin.provides["assistant.process.v1"](
                {"conversation_id": "a", "turn_id": t1}, CONTEXT
            )
        )
        await asyncio.wait_for(first_call.wait(), 2)
        run_task = asyncio.create_task(plugin.run())
        await asyncio.sleep(0.05)
        conn = sqlite3.connect(state_dir(tmp_path) / "conversation.sqlite3")
        raw_state = conn.execute(
            "SELECT state FROM turns WHERE turn_id = ?", (t1,)
        ).fetchone()
        conn.close()
        assert raw_state is not None and raw_state[0] == "running"
        gate.release()
        outcome = await external
        assert outcome == {
            "conversation_id": "a",
            "turn_id": t1,
            "state": "answered",
        }
        await asyncio.wait_for(worker_process_done.wait(), 2)
        store = ConversationStore(state_dir(tmp_path), "assistant")
        row2 = store.get_turn("a", t2)
        store.close()
        assert row2 is not None
        assert row2.state == "answered"
        run_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_task
    finally:
        await plugin.close()


async def test_store_error_wrapped_at_service_boundary(tmp_path: Path) -> None:
    plugin = await open_plugin(tmp_path)
    try:
        state = state_dir(tmp_path)
        turn_id = await ensure_submit(plugin, "a", "i1")
        conn = sqlite3.connect(state / "conversation.sqlite3")
        conn.execute(
            "UPDATE turns SET body_json = '{oops' WHERE turn_id = ?", (turn_id,)
        )
        conn.commit()
        conn.close()
        for service in (
            "assistant.get.v2",
            "assistant.cancel.v1",
            "assistant.process.v1",
        ):
            with pytest.raises(ServiceError) as exc:
                await plugin.provides[service](
                    {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
                )
            assert exc.value.code == "assistant_store_error"
        assert isinstance(plugin._store_failure, StoreError)
        assert "битый body_json" in str(plugin._store_failure)
    finally:
        await plugin.close()
