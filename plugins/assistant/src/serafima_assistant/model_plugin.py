"""Opt-in configured chat-model routing with the existing Assistant owner."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import AgentV1Client, load_ui_package
from serafima_plugin_sdk.contracts.assistant_models import (
    validate_model_state,
    validate_model_submit,
    validate_models_read,
    validate_models_select,
)
from serafima_plugin_sdk.contracts.assistant_sc import _id, _nonempty

from .available import prepared_config
from .change_plugin import ChangeAssistantPlugin
from .inbox import store_call
from .model_store import ModelConversationStore, digest
from .plugin import Limits, _caller


class SelectedAgent(AgentV1Client):
    def __init__(self, plugin: ModelAssistantPlugin) -> None:
        super().__init__(_caller(plugin._env, "agent"))
        self.plugin = plugin

    async def execute_v1(self, messages, invocation_context, context=None):
        store = self.plugin._models()
        ref = invocation_context["conversation_ref"]
        row = store.get_turn(ref["conversation_id"], invocation_context["turn_id"])
        if (
            ref["provider_instance_id"] != store.provider_instance_id
            or row is None
            or row.source_kind != "user_input"
        ):
            raise ServiceError(
                "origin_unavailable", "Ход не относится к этому ассистенту", {}
            )
        route = store.model_route(invocation_context["turn_id"])
        if route is None:
            if "model_ref" in row.request:
                raise ServiceError(
                    "assistant_store_error",
                    "Сохранённый выбор модели хода недоступен",
                    {},
                )
            return await super().execute_v1(messages, invocation_context, context)
        if self.plugin._route(str(route["model_id"])) != route:
            raise ServiceError(
                "model_route_changed",
                "Сохранённая модель изменилась. Этот ход не переключён на другую модель",
                {},
            )
        client = AgentV1Client(_caller(self.plugin._env, str(route["agent_binding"])))
        return await client.execute_v1(messages, invocation_context, context)


class ModelAssistantPlugin(ChangeAssistantPlugin):
    _store_type = ModelConversationStore

    def __init__(
        self,
        limits: Limits,
        env: PluginEnv,
        authority: JsonObject,
        options: list[JsonObject],
        default: str | None,
    ) -> None:
        super().__init__(limits, env, authority)
        self._model_options = deepcopy(options)
        self._default_model = default
        self._catalog_revision = digest(
            {"options": self._model_options, "default_model_id": default}
        )
        self.requires = {
            **self.requires,
            **{str(option["agent_binding"]): "agent.execute.v1" for option in options},
        }
        self._agent_client = SelectedAgent(self)
        self.contributions = load_ui_package(
            "serafima_assistant", "data/model-contributions.toml", owner=env.artifact
        )
        self.provides.update(
            {
                "assistant.models.read.v1": self._models_read,
                "assistant.models.select.v1": self._models_select,
                "assistant.models.requests.v1": self._models_request,
                "assistant.submit.v2": self._model_submit,
            }
        )

    def _models(self) -> ModelConversationStore:
        store = self._require_store()
        if not isinstance(store, ModelConversationStore):
            raise ServiceError(
                "assistant_store_error", "Настройки модели недоступны", {}
            )
        return store

    def _route(self, model_id: str) -> JsonObject:
        option = next(
            (item for item in self._model_options if item["model_id"] == model_id), None
        )
        if option is None:
            raise ServiceError(
                "model_unavailable",
                "Выбранная модель отсутствует в текущем профиле",
                {},
            )
        rows = {
            str(row["instance_id"]): row
            for row in self._env.composition().to_json()["instances"]
        }
        own = rows[self._env.instance_id]
        ids = cast(list[str], option["route_instance_ids"])
        selected = own["bindings"].get(option["agent_binding"])
        if selected not in ids or any(identifier not in rows for identifier in ids):
            raise ConfigError("Маршрут модели относится к другой композиции")
        agent = rows[selected]
        model = agent["bindings"].get("model")
        if (
            model not in ids
            or "agent.execute.v1" not in agent["provides"]
            or "model.complete.v0" not in rows[model]["provides"]
        ):
            raise ConfigError(
                "Маршрут модели не поддерживает выбранный способ исполнения"
            )
        availability = {
            str(row["instance_id"]): row["status"]
            for row in self._env.availability().to_json()["instances"]
        }
        if any(availability.get(identifier) != "available" for identifier in ids):
            raise ServiceError(
                "model_unavailable", "Выбранная модель сейчас недоступна", {}
            )
        return {
            "model_id": model_id,
            "agent_binding": option["agent_binding"],
            "route_revision": option["route_revision"],
            "route_instance_ids": ids,
            "components": [
                {
                    "instance_id": identifier,
                    "artifact": rows[identifier]["artifact"],
                    "bindings": rows[identifier]["bindings"],
                }
                for identifier in ids
            ],
        }

    def _resolve(self, ref: JsonObject) -> JsonObject:
        if ref["catalog_revision"] != self._catalog_revision:
            raise ServiceError(
                "stale_model_catalog", "Список моделей изменился. Обновите выбор", {}
            )
        return self._route(str(ref["model_id"]))

    def _state(self, conversation_id: str | None) -> JsonObject:
        revision, current, last = self._models().preferences(conversation_id)
        models = []
        for option in self._model_options:
            reason = None
            try:
                self._route(str(option["model_id"]))
            except ServiceError as error:
                reason = error.message
            models.append(
                {
                    "model_id": option["model_id"],
                    "label": option["label"],
                    "available": reason is None,
                    "unavailable_reason": reason,
                }
            )
        return validate_model_state(
            {
                "provider_instance_id": self._env.instance_id,
                "resource_revision": revision,
                "catalog_revision": self._catalog_revision,
                "models": models,
                "default_model_id": self._default_model,
                "conversation_model_id": current,
                "last_model_id": last,
            }
        )

    async def _models_read(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            query = validate_models_read(json_copy(payload))
            return store_call(
                lambda: self._state(cast(str | None, query["conversation_id"]))
            )
        except ConfigError as error:
            raise ServiceError("bad_request", str(error), {}) from error

    async def _models_select(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            request = validate_models_select(json_copy(payload))
            return store_call(
                lambda: self._models().select_model(request, self._state, self._resolve)
            )
        except ConfigError as error:
            raise ServiceError("bad_request", str(error), {}) from error

    async def _models_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if (
            set(payload) != {"request_id"}
            or not isinstance(payload["request_id"], str)
            or not payload["request_id"].strip()
        ):
            raise ServiceError("bad_request", "Нужен ключ выбора модели", {})
        return store_call(
            lambda: self._models().model_request(str(payload["request_id"]))
        )

    async def _model_submit(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            request = validate_model_submit(json_copy(payload))
            receipt = store_call(
                lambda: self._models().admit_model(request, self._resolve)
            )
        except ConfigError as error:
            raise ServiceError("bad_request", str(error), {}) from error
        self._wake.set()
        if receipt["result"] == "interrupt_requested":
            event = self._cancel_events.get(
                (str(receipt["conversation_id"]), str(receipt["target_turn_id"]))
            )
            if event is not None:
                event.set()
        return receipt


def create(config: JsonObject, env: PluginEnv) -> ModelAssistantPlugin:
    if (
        not isinstance(config, dict)
        or "model_options" not in config
        or "default_model_id" not in config
    ):
        raise ConfigError("Нужны разрешённые варианты модели и default")
    options = deepcopy(config["model_options"])
    if not isinstance(options, list) or len(options) > 64:
        raise ConfigError("Варианты моделей должны быть ограниченным списком")
    ids, bindings = set(), set()
    for item in options:
        if not isinstance(item, dict) or set(item) != {
            "model_id",
            "label",
            "agent_binding",
            "route_revision",
            "route_instance_ids",
        }:
            raise ConfigError("Некорректный вариант модели")
        for name in ("model_id", "agent_binding"):
            _id(item[name], name)
        _nonempty(item["label"], "label")
        _nonempty(item["route_revision"], "route_revision")
        if (
            item["model_id"] in ids
            or item["agent_binding"] in bindings
            or item["agent_binding"] in ChangeAssistantPlugin.requires
            or not isinstance(item["route_instance_ids"], list)
            or len(item["route_instance_ids"]) != 2
            or len(set(item["route_instance_ids"])) != 2
        ):
            raise ConfigError("Маршрут модели повторяется или неполон")
        for identifier in item["route_instance_ids"]:
            _id(identifier, "route_instance_id")
        item["route_instance_ids"] = sorted(item["route_instance_ids"])
        ids.add(item["model_id"])
        bindings.add(item["agent_binding"])
    default = config["default_model_id"]
    if default is not None and default not in ids:
        raise ConfigError("Модель по умолчанию отсутствует в каталоге")
    plain = {
        key: item
        for key, item in config.items()
        if key not in ("model_options", "default_model_id")
    }
    limits, authority = prepared_config(plain, env)
    return ModelAssistantPlugin(
        limits,
        env,
        authority,
        cast(list[JsonObject], options),
        cast(str | None, default),
    )
