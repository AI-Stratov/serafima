from __future__ import annotations

from typing import Protocol, cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import validate_offer_input

from .config import GatewayConfig, UiTextGatewayConfig, parse_ui_text_config
from .directory import ConfiguredDirectory, IssuedDirectory
from .dispatch import ConversationAuthorizer
from .plugin import UiTextOutcomesGatewayPlugin
from .receipts import StoreUnavailable
from .ui_wire import DirectoryHandler


class DirectorySource(Protocol):
    async def read(self, context: CallContext | None = None) -> IssuedDirectory: ...

    async def authorize(
        self, conversation_id: str, context: CallContext | None = None
    ) -> None: ...


class DirectoryGatewayPlugin(UiTextOutcomesGatewayPlugin):
    def __init__(
        self, config: UiTextGatewayConfig, env: PluginEnv, directory: DirectorySource
    ) -> None:
        super().__init__(config, env)
        self._issued_directory = directory

    def _receipt_destinations(self) -> frozenset[str] | None:
        return None

    def _dispatch_authorizer(self) -> ConversationAuthorizer | None:
        return self._issued_directory.authorize

    def _directory_handler(self) -> DirectoryHandler | None:
        return self._directory_wire

    async def _directory_wire(self, payload: JsonObject) -> JsonObject:
        if payload != {}:
            raise ServiceError(
                "bad_request", "Каталог разговоров не принимает параметры", {}
            )
        directory = await self._issued_directory.read()
        return directory.wire(
            cast(GatewayConfig, self._text_config), self._text_protocol
        )

    async def _offer(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            validated = validate_offer_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        destination = cast(str, cast(JsonObject, validated["target"])["destination"])
        await self._issued_directory.authorize(destination, context)
        try:
            return self._require_receipts().offer(
                validated, destinations=frozenset({destination})
            )
        except StoreUnavailable as exc:
            raise ServiceError("failed", "receipt store недоступен", {}) from exc


class IdentityGatewayPlugin(DirectoryGatewayPlugin):
    def __init__(self, config: UiTextGatewayConfig, env: PluginEnv) -> None:
        super().__init__(config, env, ConfiguredDirectory(env, config))


def create(config: JsonObject, env: PluginEnv) -> IdentityGatewayPlugin:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return IdentityGatewayPlugin(parse_ui_text_config(config), env)


def create_cabinet(config: JsonObject, env: PluginEnv) -> UiTextOutcomesGatewayPlugin:
    from .cabinet import CabinetGatewayPlugin
    from .config import parse_ui_text_cabinet_config

    class IdentityCabinetGatewayPlugin(IdentityGatewayPlugin, CabinetGatewayPlugin):
        pass

    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return IdentityCabinetGatewayPlugin(parse_ui_text_cabinet_config(config), env)
