from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import (
    AgentClient,
    AssistantEnrichmentClient,
    AgentV1Client,
    Caller,
    DeliveryClient,
    ScopedAssistantContextClient,
    WorkClient,
    WorkFailureClient,
    validate_sc_cancel_output,
    validate_sc_process_output,
    validate_sc_turn_id_input,
)

from . import replies
from .conversation import Drain, Scheduler
from .context import SOURCE_PROMPT, process_turn
from .history import get_v2, history_v2, get_v3, history_v3
from .failures import accept_failure
from .inbox import ensure_v1, store_call, submit_v1
from .origin import read_origin
from .results import accept_event, get_result
from .store import ConversationStore, SCTurnRow, StoreError

PLUGIN_ID = "serafima.assistant"
CONFIG_KEYS = (
    "max_history_turns",
    "max_context_chars",
    "max_prepared_chars",
    "max_active_conversations",
)


@dataclass(frozen=True)
class Limits:
    max_history_turns: int
    max_context_chars: int
    max_prepared_chars: int
    max_active_conversations: int


def _caller(env: PluginEnv, alias: str) -> Caller:
    async def invoke(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await env.call(alias, payload, context)

    return invoke


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"config.{key} должен быть положительным целым числом")
    return value


def _turn_id_input(payload: JsonObject) -> JsonObject:
    try:
        return validate_sc_turn_id_input(json_copy(payload), "input")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc


class AssistantPlugin:
    plugin_id = PLUGIN_ID
    api_version = "0.1"
    requires = {
        "agent": "agent.execute.v0",
        "context": "assistant.context.collect.v1",
        "delivery_offer": "delivery.offer.v0",
        "delivery_lookup": "delivery.lookup.v0",
        "process": "assistant.process.v1",
    }
    contributions: tuple = ()

    def __init__(self, limits: Limits, env: PluginEnv) -> None:
        self._limits = limits
        self._env = env
        self._store: ConversationStore | None = None
        self._scheduler: Scheduler | None = None
        self._cancel_events: dict[tuple[str, str], asyncio.Event] = {}
        self._wake = asyncio.Event()
        self._wake_delivery = asyncio.Event()
        self._delivery_cursor: str | None = None
        self._store_failure: StoreError | ServiceError | None = None
        self._enrichment_client: AssistantEnrichmentClient | None = None
        self._enrichment_provider: str | None = None
        self._context_client = ScopedAssistantContextClient(_caller(env, "context"))
        agent = AgentClient(_caller(env, "agent"))
        self._agent_client: AgentClient | AgentV1Client = agent
        self._reaction_agent_client = agent
        self._delivery_client = DeliveryClient(
            _caller(env, "delivery_offer"), _caller(env, "delivery_lookup")
        )
        self.provides = {
            "assistant.conversation.ensure.v1": self._ensure,
            "assistant.submit.v1": self._submit,
            "assistant.get.v2": self._get,
            "assistant.cancel.v1": self._cancel,
            "assistant.history.v2": self._history,
            "assistant.process.v1": self._process,
            "assistant.context.collect.v1": self._collect,
        }

    def _require_store(self) -> ConversationStore:
        if self._store is None:
            raise ServiceError("assistant_store_error", "store не открыт", {})
        return self._store

    def _store_signal(self, exc: StoreError | ServiceError) -> ServiceError:
        if self._store_failure is None:
            self._store_failure = exc
        self._wake.set()
        if isinstance(exc, ServiceError):
            return exc
        return ServiceError("assistant_store_error", str(exc), {})

    async def _collect(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return await self._env.call("context", payload, context)

    async def _ensure(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return store_call(lambda: ensure_v1(self._require_store(), payload))

    async def _submit(self, payload: JsonObject, context: CallContext) -> JsonObject:
        result = store_call(lambda: submit_v1(self._require_store(), payload))
        self._wake.set()
        if result["result"] == "interrupt_requested":
            event = self._cancel_events.get(
                (
                    cast(str, result["conversation_id"]),
                    cast(str, result["target_turn_id"]),
                )
            )
            if event is not None:
                event.set()
        return result

    async def _get(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return store_call(lambda: get_v2(self._require_store(), payload))

    async def _history(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return store_call(lambda: history_v2(self._require_store(), payload))

    async def _cancel(self, payload: JsonObject, context: CallContext) -> JsonObject:
        validated = _turn_id_input(payload)
        conversation_id = cast(str, validated["conversation_id"])
        turn_id = cast(str, validated["turn_id"])
        try:
            result = self._require_store().cancel(conversation_id, turn_id)
        except StoreError as exc:
            raise self._store_signal(exc) from exc
        if result["state"] == "cancelled":
            self._wake.set()
        elif result["state"] == "running":
            event = self._cancel_events.get((conversation_id, turn_id))
            if event is not None:
                event.set()
        try:
            validate_sc_cancel_output(result, "output")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("assistant_store_error", str(exc), {}) from exc
        return result

    async def _process(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        validated = _turn_id_input(payload)
        conversation_id = cast(str, validated["conversation_id"])
        turn_id = cast(str, validated["turn_id"])
        execution = (
            None
            if context is None
            else {"run_id": context.run_id, "call_id": context.call_id}
        )
        try:
            store = self._require_store()
            existing = store.get_turn(conversation_id, turn_id)
            if existing is not None and existing.state == "running":
                return _process_output(
                    {
                        "conversation_id": conversation_id,
                        "turn_id": turn_id,
                        "state": "running",
                    }
                )
        except (StoreError, ServiceError) as exc:
            raise self._store_signal(exc) from exc
        key = (conversation_id, turn_id)
        wake = asyncio.Event()

        def register_cancel_event() -> None:
            self._cancel_events[key] = wake

        result: JsonObject | None = None
        try:
            pipeline = asyncio.create_task(
                process_turn(
                    store,
                    conversation_id,
                    turn_id,
                    execution=execution,
                    max_active_conversations=self._limits.max_active_conversations,
                    source_prompt=SOURCE_PROMPT,
                    max_history_turns=self._limits.max_history_turns,
                    max_context_chars=self._limits.max_context_chars,
                    max_prepared_chars=self._limits.max_prepared_chars,
                    context_client=self._context_client,
                    enrichment_client=self._enrichment_client,
                    enrichment_provider=self._enrichment_provider,
                    agent_client=self._agent_client,
                    reaction_agent_client=self._reaction_agent_client,
                    context=context,
                    register_cancel_event=register_cancel_event,
                )
            )
            waiter = asyncio.create_task(wake.wait())
            try:
                await asyncio.wait(
                    {pipeline, waiter}, return_when=asyncio.FIRST_COMPLETED
                )
            except asyncio.CancelledError:
                await _reap(pipeline, waiter, cancel=True)
                raise
            await _reap(waiter, cancel=True)
            if pipeline.done():
                failure = pipeline.exception()
                if failure is not None:
                    raise failure
                result = pipeline.result()
            else:
                pipeline.cancel()
                await asyncio.gather(pipeline, return_exceptions=True)
                row = self._require_store().get_turn(conversation_id, turn_id)
                result = {
                    "conversation_id": conversation_id,
                    "turn_id": turn_id,
                    "state": cast(str, row.state) if row is not None else "cancelled",
                }
        except StoreError as exc:
            raise self._store_signal(exc) from exc
        except ServiceError as exc:
            if exc.code == "assistant_store_error":
                raise self._store_signal(exc) from exc
            raise
        finally:
            if self._cancel_events.get(key) is wake:
                del self._cancel_events[key]
            self._wake.set()
            if result is not None and result.get("state") == "answered":
                self._wake_delivery.set()
        return _process_output(result)

    def _open_store(self) -> ConversationStore:
        return ConversationStore(self._env.state_dir, self._env.instance_id)

    async def open(self) -> None:
        store = self._open_store()
        try:
            if (
                "assistant.result.accept.v1" not in self.provides
                and store.has_work_results()
            ):
                raise ConfigError(
                    "профиль чата не поддерживает сохранённые результаты работ"
                )
            if (
                "assistant.failure.accept.v1" not in self.provides
                and store.has_work_failures()
            ):
                raise ConfigError(
                    "профиль чата не поддерживает сохранённые сообщения об ошибках работ"
                )
            if store.pending_replies():
                self._wake_delivery.set()
            if any(
                store.next_candidate(conversation_id)
                for conversation_id in store.conversation_ids()
            ):
                self._wake.set()
        except BaseException:
            store.close()
            raise
        self._store = store
        self._scheduler = Scheduler(
            store,
            self._limits.max_active_conversations,
            self._scheduled_process,
            self._wake,
        )

    async def close(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    async def run(self) -> None:
        scheduler = asyncio.create_task(self._scheduler_worker())
        delivery = asyncio.create_task(self._delivery_worker())
        try:
            await asyncio.wait(
                {scheduler, delivery}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            await _reap(scheduler, delivery, cancel=True)
            await _reap(*self._roots(), cancel=True)
        for task in (scheduler, delivery):
            if not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    raise exc
        raise RuntimeError("воркер завершился до остановки runtime")

    def _roots(self) -> list[asyncio.Task[None]]:
        if self._scheduler is None:
            return []
        return self._scheduler.roots()

    async def _scheduled_process(
        self, conversation_id: str, turn_id: str
    ) -> JsonObject:
        return await self._env.call(
            "process",
            {"conversation_id": conversation_id, "turn_id": turn_id},
            None,
        )

    async def _scheduler_worker(self) -> None:
        scheduler = self._require_scheduler()
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                if self._store_failure is not None:
                    raise self._store_failure
                if scheduler.failure is not None:
                    raise scheduler.failure
                if scheduler.drain_reason is not None:
                    raise Drain from scheduler.drain_reason
                scheduler.dispatch()
        except Drain:
            await asyncio.Event().wait()

    def _require_scheduler(self) -> Scheduler:
        if self._scheduler is None:
            raise ServiceError("assistant_store_error", "scheduler не открыт", {})
        return self._scheduler

    async def _delivery_worker(self) -> None:
        try:
            while True:
                await self._wake_delivery.wait()
                self._wake_delivery.clear()
                while await self._delivery_pass():
                    pass
        except Drain:
            await asyncio.Event().wait()

    async def _delivery_pass(self) -> bool:
        store = self._require_store()
        rows = store.pending_replies()
        for row in self._delivery_rotation(rows):
            await replies.resolve_reply(store, self._delivery_client, row)
            self._delivery_cursor = row.conversation_id
        return bool(rows)

    def _delivery_rotation(self, rows: list[SCTurnRow]) -> list[SCTurnRow]:
        conversations = {row.conversation_id for row in rows}
        if self._delivery_cursor not in conversations:
            return rows
        start = (
            next(
                index
                for index, row in enumerate(rows)
                if row.conversation_id == self._delivery_cursor
            )
            + 1
        )
        return rows[start:] + rows[:start]


async def _reap(*tasks: asyncio.Task[Any], cancel: bool) -> None:
    if cancel:
        for task in tasks:
            if not task.done():
                task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _process_output(result: object) -> JsonObject:
    try:
        return validate_sc_process_output(result, "output")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc


class AssistantARPlugin(AssistantPlugin):
    requires = {
        **AssistantPlugin.requires,
        "reaction_agent": "agent.execute.v0",
        "accepted_result": "work.result.read.v1",
    }

    def __init__(self, limits: Limits, env: PluginEnv) -> None:
        super().__init__(limits, env)
        self._reaction_agent_client = AgentClient(_caller(env, "reaction_agent"))
        self._work_client = WorkClient(_caller(env, "accepted_result"))
        self.provides = {
            **self.provides,
            "assistant.result.accept.v1": self._accept,
            "assistant.result.get.v1": self._result_get,
        }

    async def _accept(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            receipt = await accept_event(
                self._require_store(), self._work_client, payload
            )
        except StoreError as exc:
            raise ServiceError("assistant_store_error", str(exc), {}) from exc
        self._wake.set()
        return receipt

    async def _result_get(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return store_call(lambda: get_result(self._require_store(), payload))


class AssistantOriginPlugin(AssistantARPlugin):
    requires = {**AssistantARPlugin.requires, "agent": "agent.execute.v1"}

    def __init__(self, limits: Limits, env: PluginEnv) -> None:
        super().__init__(limits, env)
        self._agent_client = AgentV1Client(_caller(env, "agent"))
        self.provides = {
            **self.provides,
            "assistant.origin.read.v0": self._origin_read,
        }

    async def _origin_read(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return store_call(lambda: read_origin(self._require_store(), payload))


def _limits(config: JsonObject) -> Limits:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    if set(config) != set(CONFIG_KEYS):
        raise ConfigError(
            f"config должен содержать ровно ключи {', '.join(CONFIG_KEYS)}"
        )
    return Limits(
        _positive_int(config["max_history_turns"], "max_history_turns"),
        _positive_int(config["max_context_chars"], "max_context_chars"),
        _positive_int(config["max_prepared_chars"], "max_prepared_chars"),
        _positive_int(config["max_active_conversations"], "max_active_conversations"),
    )


class AssistantChatV1Plugin(AssistantPlugin):
    requires = {**AssistantPlugin.requires, "agent": "agent.execute.v1"}

    def __init__(self, limits: Limits, env: PluginEnv) -> None:
        super().__init__(limits, env)
        self._agent_client = AgentV1Client(_caller(env, "agent"))


def create_chat(config: JsonObject, env: PluginEnv) -> AssistantPlugin:
    return AssistantPlugin(_limits(config), env)


def create_chat_v1(config: JsonObject, env: PluginEnv) -> AssistantChatV1Plugin:
    return AssistantChatV1Plugin(_limits(config), env)


def create_ar(config: JsonObject, env: PluginEnv) -> AssistantARPlugin:
    return AssistantARPlugin(_limits(config), env)


def create_ar_origin(config: JsonObject, env: PluginEnv) -> AssistantOriginPlugin:
    return AssistantOriginPlugin(_limits(config), env)


class AssistantOutcomesPlugin(AssistantOriginPlugin):
    requires = {
        **AssistantOriginPlugin.requires,
        "failure_source": "work.failure.read.v1",
    }

    def __init__(self, limits: Limits, env: PluginEnv) -> None:
        super().__init__(limits, env)
        self._failure_source = WorkFailureClient(_caller(env, "failure_source"))
        del self.provides["assistant.get.v2"]
        del self.provides["assistant.history.v2"]
        self.provides.update(
            {
                "assistant.get.v3": self._get_v3,
                "assistant.history.v3": self._history_v3,
                "assistant.failure.accept.v1": self._failure_accept,
            }
        )

    async def _get_v3(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return store_call(lambda: get_v3(self._require_store(), payload))

    async def _history_v3(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return store_call(lambda: history_v3(self._require_store(), payload))

    async def _failure_accept(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            receipt = await accept_failure(
                self._require_store(), self._failure_source, payload
            )
        except StoreError as exc:
            raise self._store_signal(exc) from exc
        self._wake.set()
        return receipt


def create_outcomes_origin(
    config: JsonObject, env: PluginEnv
) -> AssistantOutcomesPlugin:
    return AssistantOutcomesPlugin(_limits(config), env)
