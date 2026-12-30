from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    ServiceCaller,
    identify_package,
)
from serafima_assistant.plugin import AssistantPlugin, create_chat
from serafima_assistant.store import ConversationStore

TARGET: JsonObject = {"route": "fixture", "destination": "owner"}

CONFIG: JsonObject = {
    "max_history_turns": 8,
    "max_context_chars": 4000,
    "max_prepared_chars": 24000,
    "max_active_conversations": 2,
}

CONTEXT = CallContext(run_id="run-1", call_id="call-1", parent_call_id=None)

RELEASE_RULE_BLOCK: JsonObject = {
    "source_ref": "fixture:assistant-release-rule",
    "text": "Релиз nimbus-web подтверждай по deploy-prod. Статус MR не доказывает выкатку",
}

SC_BODY_KEYS = {
    "accepted_at",
    "cancel_requested",
    "execution",
    "context_basis",
    "context_materialization",
    "output",
    "error",
    "reply",
    "receipt",
    "delivery_error",
}


def sc_payload(
    conversation_id: str = "a",
    input_id: str = "i1",
    text: str = "текст",
    mode: str = "queued",
    target_turn_id: str | None = None,
) -> JsonObject:
    payload: JsonObject = {
        "conversation_id": conversation_id,
        "input_id": input_id,
        "text": text,
        "source_ref": f"fixture:{conversation_id}:{input_id}",
        "reply_to": dict(TARGET),
        "mode": mode,
    }
    if mode == "interrupt":
        payload["target_turn_id"] = target_turn_id
    return payload


RESULT_TEXT = "Отчёт:\nПроверка 🧪 завершена."
RESULT_GOAL = "Проверить README, без изменений."


def result_ref(result_id: str = "result_1", text: str = RESULT_TEXT) -> JsonObject:
    return {
        "work_ref": {"provider_instance_id": "work_ar", "work_id": "work_1"},
        "result_id": result_id,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def event_payload(
    conversation_id: str = "a",
    ref: JsonObject | None = None,
    reply_to: JsonObject | None = None,
    event_id: str | None = None,
    provider_instance_id: str = "assistant",
) -> JsonObject:
    ref = result_ref() if ref is None else ref
    work = cast("JsonObject", ref["work_ref"])
    if event_id is None:
        event_id = (
            f"{work['provider_instance_id']}:{work['work_id']}:{ref['result_id']}"
        )
    return {
        "event_id": event_id,
        "conversation_ref": {
            "provider_instance_id": provider_instance_id,
            "conversation_id": conversation_id,
        },
        "accepted_result_ref": ref,
        "reply_to": dict(reply_to or TARGET),
    }


def work_stub(
    reads: list[JsonObject],
    *,
    text: str = RESULT_TEXT,
    goal: str = RESULT_GOAL,
    conversation_id: str = "a",
    reply_to: JsonObject | None = None,
    assistant_return: "JsonObject | None | object" = "match",
    error: Exception | None = None,
) -> ServiceCaller:
    target: JsonObject = {
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": conversation_id,
        },
        "reply_to": dict(reply_to or TARGET),
    }

    async def caller(payload: JsonObject, context: CallContext | None) -> JsonObject:
        reads.append(dict(payload))
        if error is not None:
            raise error
        return {
            "accepted_result_ref": payload["accepted_result_ref"],
            "text": text,
            "goal": goal,
            "assistant_return": (
                target if assistant_return == "match" else assistant_return
            ),
        }

    return caller


def raw_connect(state_dir: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(state_dir / "conversation.sqlite3")
    conn.row_factory = sqlite3.Row
    return conn


def raw_count(state_dir: Path, table: str) -> int:
    conn = raw_connect(state_dir)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


@pytest.fixture
def sc(tmp_path: Path) -> Iterator[ConversationStore]:
    instance = ConversationStore(tmp_path / "state", "assistant")
    yield instance
    instance.close()


class EnvStub:

    def __init__(
        self, state_dir: Path, callers: dict[str, ServiceCaller] | None = None
    ) -> None:
        self.instance_id = "assistant"
        self.state_dir = state_dir
        self.artifact = identify_package("serafima-assistant", "serafima_assistant")
        self._callers = dict(callers or {})

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._callers[alias](payload, context)

    async def call_ref(
        self, ref: Any, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        raise ConfigError("call_ref не поддерживается")

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        raise ConfigError("emit не поддерживается")

    def spawn(self, coroutine: Any) -> Any:
        coroutine.close()
        raise ConfigError("spawn не поддерживается")

    def composition(self) -> Any:
        raise ConfigError("composition не поддерживается")


def stub_context(collected: list[JsonObject] | None = None) -> ServiceCaller:
    blocks = [dict(RELEASE_RULE_BLOCK)] if collected is None else collected

    async def caller(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return {"blocks": [dict(block) for block in blocks]}

    return caller


def stub_agent(text: str = "готово", gate: "Gate | None" = None) -> ServiceCaller:
    async def caller(payload: JsonObject, context: CallContext | None) -> JsonObject:
        if gate is not None:
            gate.entered.set()
            await gate.wait_release()
        return {
            "text": text,
            "appended_messages": [
                {"role": "assistant", "content": text, "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    return caller


class Gate:

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._release = asyncio.Event()

    def release(self) -> None:
        self._release.set()

    async def wait_release(self) -> None:
        await self._release.wait()


def make_plugin(
    state_dir: Path,
    callers: dict[str, ServiceCaller] | None = None,
    overrides: dict[str, int] | None = None,
) -> AssistantPlugin:
    config = dict(CONFIG)
    config.update(overrides or {})
    return create_chat(config, EnvStub(state_dir, callers))


async def ensure_submit(
    plugin: AssistantPlugin,
    conversation_id: str = "a",
    input_id: str = "i1",
    text: str = "текст",
    mode: str = "queued",
    target_turn_id: str | None = None,
) -> str:
    await plugin.provides["assistant.conversation.ensure.v1"](
        {"conversation_id": conversation_id}, CONTEXT
    )
    receipt = await plugin.provides["assistant.submit.v1"](
        sc_payload(conversation_id, input_id, text, mode, target_turn_id), CONTEXT
    )
    return str(receipt["turn_id"])
