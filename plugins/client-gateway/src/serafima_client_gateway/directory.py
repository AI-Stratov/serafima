from __future__ import annotations

from dataclasses import dataclass, replace
from typing import cast

from serafima_plugin_api import CallContext, ConfigError, PluginEnv, ServiceError
from serafima_plugin_api.context import JsonObject
from serafima_plugin_sdk import (
    validate_ensure_output,
    validate_workspace_directory_output,
)

from .config import ConversationConfig, GatewayConfig, UiTextGatewayConfig, is_id
from .ui_wire import d_hello


@dataclass(frozen=True)
class IssuedDirectory:
    provider_instance_id: str
    resource_revision: str
    default_conversation_id: str
    conversations: tuple[ConversationConfig, ...]

    @property
    def conversation_ids(self) -> frozenset[str]:
        return frozenset(item.conversation_id for item in self.conversations)

    def wire(self, config: GatewayConfig, protocol: str) -> JsonObject:
        configured = replace(
            config,
            conversations=self.conversations,
            default_conversation_id=self.default_conversation_id,
        )
        return {
            "provider_instance_id": self.provider_instance_id,
            "resource_revision": self.resource_revision,
            "hello": d_hello(configured, protocol),
        }


def parse_directory(value: object, expected_provider: str) -> IssuedDirectory:
    output = validate_workspace_directory_output(value, "directory")
    provider = cast(str, output["provider_instance_id"])
    if provider != expected_provider:
        raise ConfigError("Каталог относится к другому ассистенту")
    conversations = tuple(
        ConversationConfig(
            cast(str, cast(JsonObject, row["conversation_ref"])["conversation_id"]),
            cast(str, row["title"]),
        )
        for row in cast(list[JsonObject], output["conversations"])
    )
    return IssuedDirectory(
        provider,
        cast(str, output["resource_revision"]),
        cast(str, output["default_conversation_id"]),
        conversations,
    )


def assistant_provider(env: PluginEnv) -> str:
    instances = env.composition().to_json()["instances"]
    for instance in cast(list[JsonObject], instances):
        if instance["instance_id"] == env.instance_id:
            bindings = cast(JsonObject, instance["bindings"])
            provider = bindings.get("assistant_ensure")
            aliases = (
                "assistant_submit",
                "assistant_cancel",
                "assistant_get",
                "assistant_history",
            )
            if not is_id(provider) or any(
                bindings.get(alias) != provider for alias in aliases
            ):
                raise ConfigError(
                    "Все операции разговора должны использовать одного ассистента"
                )
            return cast(str, provider)
    raise ConfigError("Gateway отсутствует в composition")


class ConfiguredDirectory:
    def __init__(self, env: PluginEnv, config: UiTextGatewayConfig) -> None:
        self._env = env
        self._config = config
        self._provider: str | None = None

    async def read(self, context: CallContext | None = None) -> IssuedDirectory:
        try:
            if self._provider is None:
                self._provider = assistant_provider(self._env)
            for conversation in self._config.conversations:
                result = validate_ensure_output(
                    await self._env.call(
                        "assistant_ensure",
                        {"conversation_id": conversation.conversation_id},
                        context,
                    ),
                    "output",
                )
                if result["conversation_ref"] != {
                    "provider_instance_id": self._provider,
                    "conversation_id": conversation.conversation_id,
                }:
                    raise ConfigError("Разговор относится к другому ассистенту")
            return IssuedDirectory(
                self._provider,
                "ws1",
                self._config.default_conversation_id,
                self._config.conversations,
            )
        except (ConfigError, ServiceError) as exc:
            raise ServiceError(
                "directory_unavailable", "Каталог разговоров недоступен", {}
            ) from exc

    async def authorize(
        self, conversation_id: str, context: CallContext | None = None
    ) -> None:
        if conversation_id not in {
            item.conversation_id for item in self._config.conversations
        }:
            raise ServiceError(
                "not_found", "Разговор недоступен в этом подключении", {}
            )
        await self.read(context)


class WorkspaceDirectory:
    def __init__(self, env: PluginEnv) -> None:
        self._env = env
        self._provider: str | None = None

    def bind(self) -> None:
        self._provider = assistant_provider(self._env)

    async def read(self, context: CallContext | None = None) -> IssuedDirectory:
        try:
            if self._provider is None:
                self.bind()
            result = await self._env.call("workspace_directory", {}, context)
            return parse_directory(result, cast(str, self._provider))
        except (ConfigError, ServiceError) as exc:
            raise ServiceError(
                "directory_unavailable", "Каталог разговоров недоступен", {}
            ) from exc

    async def authorize(
        self, conversation_id: str, context: CallContext | None = None
    ) -> None:
        directory = await self.read(context)
        if conversation_id not in directory.conversation_ids:
            raise ServiceError(
                "not_found", "Разговор недоступен в этом подключении", {}
            )
