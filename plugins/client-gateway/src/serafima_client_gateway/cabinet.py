from __future__ import annotations

from typing import cast

from fastapi import FastAPI
from serafima_plugin_api import ConfigError, JsonObject, PluginEnv, ServiceError
from serafima_plugin_sdk.connection_store import (
    UrlTokenOnlyConnectionStore,
    resolve_connection_directory,
)

from .config import (
    GatewayConfig,
    UiTextCabinetGatewayConfig,
    parse_ui_text_cabinet_config,
)
from .plugin import UiTextOutcomesGatewayPlugin
from .ui_server import create_ui_app
from .ui_wire import build_ui_hello, d_hello


class CabinetGatewayPlugin(UiTextOutcomesGatewayPlugin):
    def __init__(self, config: UiTextCabinetGatewayConfig, env: PluginEnv) -> None:
        super().__init__(config, env)
        self._store: UrlTokenOnlyConnectionStore | None = None

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        super()._prepare(environ, server_id, bearer)
        config = cast(UiTextCabinetGatewayConfig, self._config)
        self._store = UrlTokenOnlyConnectionStore(
            resolve_connection_directory(
                config.connection_dir_env, environ, label="подключения GitLab"
            ),
            url_label="GitLab",
            unavailable_message="Хранилище подключения GitLab недоступно",
            bad_request_message="Некорректные данные подключения GitLab",
        )

    def _build_app(self, bearer: str) -> FastAPI:
        text_config = cast(GatewayConfig, self._text_config)
        hello = build_ui_hello(
            self._require_server_id(),
            d_hello(text_config, self._text_protocol),
            directory_enabled=self._directory_handler() is not None,
        )
        hello["features"] = [*cast(list, hello["features"]), "gitlab.credentials.v1"]
        return create_ui_app(
            self._env,
            hello,
            bearer,
            d_config=text_config,
            text_protocol=self._text_protocol,
            credential_handler=self._credential_command,
            directory_handler=self._directory_handler(),
            ensure_conversations=self._ensure_issued_conversations(),
        )

    async def _credential_command(self, op: str, payload: JsonObject) -> JsonObject:
        config = cast(UiTextCabinetGatewayConfig, self._config)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"instance_id", "input"}
            or not isinstance(payload["input"], dict)
        ):
            raise ServiceError("bad_request", "Некорректные данные подключения", {})
        if payload["instance_id"] != config.credential_instance_id:
            raise ServiceError(
                "unavailable", "Подключение недоступно в выбранной области", {}
            )
        store = self._store
        if store is None:
            raise ServiceError("unavailable", "Управление подключением недоступно", {})
        if op == "gitlab.credentials.replace":
            return store.replace(payload["input"])
        if op == "gitlab.credentials.remove":
            return store.remove(payload["input"])
        raise ServiceError("unsupported", "Операция подключения не поддерживается", {})


def create(config: JsonObject, env: PluginEnv) -> CabinetGatewayPlugin:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return CabinetGatewayPlugin(parse_ui_text_cabinet_config(config), env)
