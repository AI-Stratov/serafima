import asyncio
import hashlib

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json, json_copy

from conftest import (
    CONFIG,
    CONTEXT,
    EnvStub,
    Gate,
    ensure_submit,
    event_payload,
    make_plugin,
    stub_agent,
    work_stub,
)
from serafima_assistant.plugin import create_chat
from serafima_assistant.static_context import create as create_context

BLOCKS = [{"source_ref": "config:instructions", "text": "Отвечай по существу вопроса."}]


def chat_at(path, calls, *, agent=None):
    env = EnvStub(path)
    context = create_context({"blocks": BLOCKS}, env)
    delivered = asyncio.Queue()
    receipts = {}

    async def execute(payload, context):
        calls.append(json_copy(payload))
        return await stub_agent(f"Ответ {len(calls)}")(payload, context)

    async def offer(payload, context):
        receipt = {
            "message_id": payload["message_id"],
            "handoff": "accepted",
            "channel": "not_observed",
            "intent_sha256": hashlib.sha256(
                canonical_json(payload).encode("utf-8")
            ).hexdigest(),
            "receipt_ref": f"text:owner:{payload['message_id']}",
        }
        receipts[payload["message_id"]] = receipt
        delivered.put_nowait(json_copy(payload))
        return receipt

    async def lookup(payload, context):
        receipt = receipts.get(payload["message_id"])
        return {
            "message_id": payload["message_id"],
            "receipt": receipt,
            "lookup": "found" if receipt else "not_found",
        }

    plugin = create_chat(dict(CONFIG), env)
    env._callers = {
        "context": context.provides["assistant.context.collect.v1"],
        "agent": agent or execute,
        "delivery_offer": offer,
        "delivery_lookup": lookup,
        "process": plugin.provides["assistant.process.v1"],
    }
    return plugin, delivered


async def stop(plugin, task=None):
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await plugin.close()


def test_chat_has_no_work_dependencies_or_result_services(tmp_path):
    plugin, _ = chat_at(tmp_path, [])
    assert plugin.requires == {
        "agent": "agent.execute.v0",
        "context": "assistant.context.collect.v1",
        "delivery_offer": "delivery.offer.v0",
        "delivery_lookup": "delivery.lookup.v0",
        "process": "assistant.process.v1",
    }
    assert set(plugin.provides) == {
        "assistant.conversation.ensure.v1",
        "assistant.submit.v1",
        "assistant.get.v2",
        "assistant.history.v2",
        "assistant.cancel.v1",
        "assistant.process.v1",
        "assistant.context.collect.v1",
    }


@pytest.mark.parametrize(
    "config",
    [
        [],
        {**CONFIG, "extra": True},
        {**CONFIG, "max_context_chars": False},
        {"max_context_chars": 1},
    ],
)
def test_chat_config_is_strict(tmp_path, config):
    with pytest.raises(ConfigError):
        create_chat(config, EnvStub(tmp_path))


@pytest.mark.asyncio
async def test_arbitrary_chat_history_delivery_and_reopen(tmp_path):
    calls = []
    plugin, delivered = chat_at(tmp_path, calls)
    await plugin.open()
    task = asyncio.create_task(plugin.run())
    conversation = "personal_chat_2026"
    texts = ["Расскажи о движении планет 🪐", "А что влияет на скорость?"]
    try:
        turns = []
        for index, text in enumerate(texts):
            turns.append(
                await ensure_submit(plugin, conversation, f"input-{index}", text)
            )
            delivery = await asyncio.wait_for(delivered.get(), 2)
            assert delivery["text"] == f"Ответ {index + 1}"
        assert len(calls) == 2
        assert texts[0] in calls[0]["messages"][-1]["content"]
        assert "Отвечай по существу вопроса." in calls[0]["messages"][-1]["content"]
        assert any(item.get("content") == "Ответ 1" for item in calls[1]["messages"])
        assert texts[1] in calls[1]["messages"][-1]["content"]
        page = await plugin.provides["assistant.history.v2"](
            {"conversation_id": conversation, "before_entry_seq": None, "limit": 10},
            CONTEXT,
        )
        assert [item["trigger"]["text"] for item in page["entries"]] == texts
        assert [item["handoff"] for item in page["entries"]] == ["accepted", "accepted"]
    finally:
        await stop(plugin, task)
    reopened, _ = chat_at(tmp_path, calls)
    await reopened.open()
    try:
        current = await reopened.provides["assistant.history.v2"](
            {"conversation_id": conversation, "before_entry_seq": None, "limit": 10},
            CONTEXT,
        )
        assert current == page
        assert await reopened.provides["assistant.process.v1"](
            {"conversation_id": conversation, "turn_id": turns[0]}, CONTEXT
        ) == {"conversation_id": conversation, "turn_id": turns[0], "state": "answered"}
        assert len(calls) == 2
    finally:
        await stop(reopened)


@pytest.mark.asyncio
async def test_queued_cancel_and_restart_execute_only_remaining_input(tmp_path):
    calls = []
    plugin, _ = chat_at(tmp_path, calls)
    await plugin.open()
    try:
        first = await ensure_submit(plugin, "ordinary", "first", "Сохрани очередь")
        cancelled = await ensure_submit(plugin, "ordinary", "second", "Это отменено")
        await plugin.provides["assistant.cancel.v1"](
            {"conversation_id": "ordinary", "turn_id": cancelled}, CONTEXT
        )
    finally:
        await stop(plugin)
    reopened, delivered = chat_at(tmp_path, calls)
    await reopened.open()
    task = asyncio.create_task(reopened.run())
    try:
        await asyncio.wait_for(delivered.get(), 2)
        page = await reopened.provides["assistant.history.v2"](
            {"conversation_id": "ordinary", "before_entry_seq": None, "limit": 10},
            CONTEXT,
        )
        assert [(item["turn_id"], item["state"]) for item in page["entries"]] == [
            (first, "answered"),
            (cancelled, "cancelled"),
        ]
        assert (
            len(calls) == 1 and "Сохрани очередь" in calls[0]["messages"][-1]["content"]
        )
    finally:
        await stop(reopened, task)


@pytest.mark.asyncio
async def test_running_chat_can_be_cancelled_without_result_provider(tmp_path):
    gate = Gate()
    plugin, _ = chat_at(tmp_path, [], agent=stub_agent("Поздний ответ", gate))
    await plugin.open()
    task = None
    try:
        turn = await ensure_submit(plugin, "ordinary", "running", "Подожди отмены")
        payload = {"conversation_id": "ordinary", "turn_id": turn}
        task = asyncio.create_task(
            plugin.provides["assistant.process.v1"](payload, CONTEXT)
        )
        await asyncio.wait_for(gate.entered.wait(), 2)
        await plugin.provides["assistant.cancel.v1"](payload, CONTEXT)
        assert (await asyncio.wait_for(task, 2))["state"] == "cancelled"
        view = await plugin.provides["assistant.get.v2"](payload, CONTEXT)
        assert view["reply_id"] is None and view["cancel_requested"] is True
    finally:
        await stop(plugin, task)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["queued", "cancelled", "running"])
async def test_chat_refuses_work_result_state_before_execution_and_ar_reopens(
    tmp_path, state
):
    ar = make_plugin(tmp_path, {"accepted_result": work_stub([])})
    await ar.open()
    try:
        await ar.provides["assistant.conversation.ensure.v1"](
            {"conversation_id": "a"}, CONTEXT
        )
        receipt = await ar.provides["assistant.result.accept.v1"](
            event_payload(), CONTEXT
        )
        turn = receipt["turn_id"]
        if state == "cancelled":
            await ar.provides["assistant.cancel.v1"](
                {"conversation_id": "a", "turn_id": turn}, CONTEXT
            )
        elif state == "running":
            ar._store.claim("a", turn, None, 2)
    finally:
        await stop(ar)
    calls = []
    chat, _ = chat_at(tmp_path, calls)
    with pytest.raises(ConfigError, match="результаты работ"):
        await chat.open()
    assert calls == [] and chat._store is None and chat._scheduler is None
    with pytest.raises(ServiceError) as exc:
        await chat.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": turn}, CONTEXT
        )
    assert exc.value.code == "assistant_store_error"
    reopened = make_plugin(tmp_path)
    await reopened.open()
    try:
        view = await reopened.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": turn}, CONTEXT
        )
        assert view["trigger"]["source_kind"] == "work_result"
        assert view["state"] == ("interrupted" if state == "running" else state)
        assert view["trigger"]["event_id"] == receipt["event_id"]
    finally:
        await stop(reopened)
