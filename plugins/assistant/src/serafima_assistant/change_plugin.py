"""Opt-in Assistant change events with exact peers and existing FIFO execution."""

from __future__ import annotations

import asyncio
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk.clients.change_ingress import (
    ChangeIngressClient,
    ChangeRouteClient,
)
from serafima_plugin_sdk.contracts import change_outcome as o

from .available import AvailableAssistantPlugin, prepared_config
from .change_events import accept
from .change_store import ChangeConversationStore
from .history import entry_view, get_v4, history_v4
from .inbox import store_call
from .plugin import Limits, _caller
from .store import StoreError


class ChangeAssistantPlugin(AvailableAssistantPlugin):
    _store_type = ChangeConversationStore
    requires = {
        **AvailableAssistantPlugin.requires,
        "change_source": "work.change.outcome.read.v1",
        "change_ingress": "work.change.ingress.read.v1",
        "change_route": "workspace.change.route.read.v1",
    }

    def __init__(self, limits: Limits, env: PluginEnv, authority: JsonObject) -> None:
        self._change_closing = False
        self._change_calls: set[asyncio.Task] = set()
        self._change_authority = authority
        narrow = {
            name: authority[name]
            for name in ("scope", "scope_sha256", "assistant_generation")
        }
        super().__init__(limits, env, narrow)
        self._change_source = ChangeIngressClient(_caller(env, "change_source"))
        self._change_ingress = ChangeIngressClient(_caller(env, "change_ingress"))
        self._change_route = ChangeRouteClient(_caller(env, "change_route"))
        self.provides.update(
            {
                name: self._owned(handler)
                for name, handler in {
                    "assistant.change.accept.v1": self._change_accept,
                    "assistant.change.get.v1": self._change_get,
                    "assistant.get.v4": self._get_v4,
                    "assistant.history.v4": self._history_v4,
                }.items()
            }
        )

    def _owned(self, handler):
        async def invoke(payload, context):
            if self._change_closing:
                raise ServiceError(
                    "unavailable", "Ассистент завершает текущие вызовы", {}
                )
            task = asyncio.current_task()
            if task is None:
                raise ConfigError("Вызову ассистента требуется управляемая задача")
            self._change_calls.add(task)
            try:
                return await handler(payload, context)
            finally:
                self._change_calls.discard(task)

        return invoke

    async def close(self) -> None:
        self._change_closing = True
        tasks = self._change_calls - {asyncio.current_task()}
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await super().close()

    def _open_store(self) -> ChangeConversationStore:
        rows = self._env.composition().to_json()["instances"]
        own = next(row for row in rows if row["instance_id"] == self._env.instance_id)
        bindings = own["bindings"]
        work = bindings.get("change_source")
        workspace = bindings.get("change_route")
        if (
            not isinstance(work, str)
            or bindings.get("change_ingress") != work
            or not isinstance(workspace, str)
            or bindings.get("context_enrichment") != workspace
            or workspace
            != cast(JsonObject, self._change_authority["scope"])["issuer_instance_id"]
        ):
            raise ConfigError(
                "Инженерные источники и контекст должны указывать на закреплённое рабочее место и Work"
            )
        self._enrichment_provider = workspace
        return self._store_type(
            self._env.state_dir,
            self._env.instance_id,
            authority=self._change_authority,
            work_provider=work,
            workspace_provider=workspace,
        )

    def _changes(self) -> ChangeConversationStore:
        store = self._require_store()
        if not isinstance(store, ChangeConversationStore):
            raise ServiceError(
                "assistant_store_error", "Инженерные исходы не подготовлены", {}
            )
        return store

    async def _change_accept(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            receipt = await accept(
                self._changes(),
                self._change_source,
                self._change_ingress,
                self._change_route,
                payload,
                context,
            )
        except StoreError as error:
            raise self._store_signal(error) from error
        self._wake.set()
        return receipt

    async def _change_get(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            value = o.validate_assistant_change_get_input(payload)
        except ConfigError as error:
            raise ServiceError("bad_request", str(error), {}) from error
        saved = store_call(
            lambda: self._changes().get_change_event(str(value["event_id"]))
        )
        if saved is None:
            raise ServiceError("not_found", "Инженерное событие не найдено", {})
        receipt = cast(JsonObject, saved["receipt"])
        row = store_call(
            lambda: self._changes().get_turn(
                str(cast(JsonObject, receipt["conversation_ref"])["conversation_id"]),
                str(receipt["turn_id"]),
            )
        )
        if row is None:
            raise ServiceError(
                "assistant_store_error", "Принятое событие не имеет хода", {}
            )
        return o.validate_assistant_change_get_output(
            {"receipt": receipt, "entry": entry_view(row, 4)}
        )

    async def _get_v4(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return store_call(lambda: get_v4(self._changes(), payload))

    async def _history_v4(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return store_call(lambda: history_v4(self._changes(), payload))


def create(config: JsonObject, env: PluginEnv) -> ChangeAssistantPlugin:
    limits, authority = prepared_config(config, env)
    return ChangeAssistantPlugin(limits, env, authority)
