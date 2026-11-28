"""Assistant with existing authority and optional task context."""

from __future__ import annotations

import json
import os
import re
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import AssistantEnrichmentClient

from .directory import check_conversations, validate_authority
from .inbox import store_call
from .plugin import AssistantOutcomesPlugin, Limits, _caller, _limits
from .store import ConversationStore


class AvailableAssistantPlugin(AssistantOutcomesPlugin):
    requires = {
        **AssistantOutcomesPlugin.requires,
        "context_enrichment": "assistant.context.enrich.v1",
    }

    def __init__(self, limits: Limits, env: PluginEnv, authority: JsonObject) -> None:
        super().__init__(limits, env)
        self._authority = authority
        self._enrichment_client = AssistantEnrichmentClient(
            _caller(env, "context_enrichment")
        )
        self.provides["assistant.directory.check.v1"] = self._check_directory

    def _open_store(self) -> ConversationStore:
        instances = cast(
            list[JsonObject], self._env.composition().to_json()["instances"]
        )
        own = next(
            row for row in instances if row["instance_id"] == self._env.instance_id
        )
        bindings = cast(JsonObject, own["bindings"])
        provider = bindings.get("context_enrichment")
        if provider != cast(JsonObject, self._authority["scope"])["issuer_instance_id"]:
            raise ConfigError("Владелец контекста не совпадает с областью разговоров")
        self._enrichment_provider = cast(str, provider)
        return ConversationStore(
            self._env.state_dir,
            self._env.instance_id,
            directory_authority=self._authority,
        )

    async def _check_directory(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        try:
            return store_call(
                lambda: check_conversations(self._require_store(), payload)
            )
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc


def prepared_config(config: JsonObject, env: PluginEnv) -> tuple[Limits, JsonObject]:
    name = config.get("directory_authority_env")
    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]{0,127}", name
    ):
        raise ConfigError("Не настроено подтверждение разговоров")
    raw = os.environ.get(name)
    if raw is None or len(raw.encode("utf-8")) > 8192:
        raise ConfigError("Не найдена подготовленная привязка разговоров")
    try:
        value = json_copy(json.loads(raw))
    except (TypeError, ValueError) as exc:
        raise ConfigError("Некорректная подготовленная привязка разговоров") from exc
    if set(value) != {
        "scope",
        "scope_sha256",
        "assistant_generation",
        "workspace_generation",
    }:
        raise ConfigError("Некорректная подготовленная привязка разговоров")
    from serafima_plugin_sdk import validate_directory_generation

    validate_directory_generation(value["workspace_generation"], "workspace_generation")
    authority = validate_authority(
        {key: value[key] for key in ("scope", "scope_sha256", "assistant_generation")},
        env.instance_id,
    )
    return (
        _limits(
            {
                key: item
                for key, item in config.items()
                if key != "directory_authority_env"
            }
        ),
        {**authority, "workspace_generation": value["workspace_generation"]},
    )


def create(config: JsonObject, env: PluginEnv) -> AvailableAssistantPlugin:
    limits, authority = prepared_config(config, env)
    narrow = {
        name: authority[name]
        for name in ("scope", "scope_sha256", "assistant_generation")
    }
    return AvailableAssistantPlugin(limits, env, narrow)
