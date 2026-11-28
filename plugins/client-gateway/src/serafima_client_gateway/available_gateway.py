"""Opt-in cabinet gateway with a confirmed conversation directory."""

from __future__ import annotations

import asyncio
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

from serafima_plugin_sdk import load_ui_package

from .cabinet import CabinetGatewayPlugin
from .config import UiTextCabinetGatewayConfig, parse_ui_text_cabinet_config
from .confirmed import ConfirmedDirectory
from .confirmed_store import validate_authority
from .directory_gateway import DirectoryGatewayPlugin


def read_authority(config: JsonObject, env: PluginEnv) -> tuple[JsonObject, JsonObject]:
    if not isinstance(config, dict) or "directory_authority_env" not in config:
        raise ConfigError("Не настроено подтверждение разговоров")
    name = config["directory_authority_env"]
    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]{0,127}", name
    ):
        raise ConfigError("Некорректное имя переменной подключения")
    raw = os.environ.get(name)
    if raw is None or len(raw.encode("utf-8")) > 8192:
        raise ConfigError("Не найдена подготовленная привязка разговоров")
    try:
        value = json_copy(json.loads(raw))
    except (TypeError, ValueError) as exc:
        raise ConfigError("Некорректная подготовленная привязка разговоров") from exc
    authority = validate_authority(value, env.instance_id)
    return {
        key: value for key, value in config.items() if key != "directory_authority_env"
    }, authority


class AvailableGatewayPlugin(DirectoryGatewayPlugin, CabinetGatewayPlugin):
    requires = {
        **CabinetGatewayPlugin.requires,
        "assistant_directory_check": "assistant.directory.check.v1",
        "workspace_directory_snapshot": "workspace.directory.snapshot.v1",
    }

    def __init__(
        self, config: UiTextCabinetGatewayConfig, env: PluginEnv, authority: JsonObject
    ) -> None:
        self._confirmed_directory = ConfirmedDirectory(env, authority)
        super().__init__(config, env, self._confirmed_directory)
        self.contributions = load_ui_package(
            "serafima_client_gateway", "resources/availability.toml", owner=env.artifact
        )
        self.provides.update(
            {
                "conversation.directory.refresh.v1": self._confirmed_directory.refresh,
                "client.availability.read.v1": self._availability,
            }
        )

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        scope = cast(JsonObject, self._confirmed_directory.store.authority["scope"])
        if scope["server_id"] != server_id:
            raise ConfigError("Разговоры принадлежат другому серверу")
        self._confirmed_directory.open()
        try:
            super()._prepare(environ, server_id, bearer)
        except BaseException:
            self._confirmed_directory.close()
            raise

    def _close_after(self) -> None:
        self._confirmed_directory.close()
        super()._close_after()

    def _ensure_issued_conversations(self) -> bool:
        return False

    async def run(self) -> None:
        server = asyncio.create_task(super().run())
        failure = asyncio.create_task(self._confirmed_directory.failed.wait())
        try:
            await asyncio.wait({server, failure}, return_when=asyncio.FIRST_COMPLETED)
            if failure.done():
                raise ConfigError("Не удалось подтвердить принадлежность разговоров")
            await server
        finally:
            for task in (server, failure):
                if not task.done():
                    task.cancel()
            await asyncio.gather(server, failure, return_exceptions=True)

    async def _availability(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        if payload != {}:
            raise ServiceError("bad_request", "Запрос не принимает параметры", {})
        runtime = self._env.availability().to_json()
        ready = (
            self._confirmed_directory._checked
            and not self._confirmed_directory.failed.is_set()
        )
        return {
            "runtime": runtime,
            "directory_ready": ready,
            "chat_ready": runtime["ready"] is True and ready,
        }


def create(config: JsonObject, env: PluginEnv) -> AvailableGatewayPlugin:
    plain, authority = read_authority(config, env)
    return AvailableGatewayPlugin(parse_ui_text_cabinet_config(plain), env, authority)
