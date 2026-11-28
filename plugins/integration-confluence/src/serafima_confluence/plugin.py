"""Plugin entrypoint for serafima.integration.confluence."""

from __future__ import annotations

from serafima_plugin_api import CallContext, JsonObject, PluginEnv, ServiceError
from serafima_plugin_sdk import load_ui_package
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_confluence.connection import (
    ManagedConfluenceConnectionStore,
    connection_directory,
)
from serafima_confluence.contracts import ConfluenceConfig, load_token, parse_config
from serafima_confluence.http_client import ConfluenceHttpClient
from serafima_confluence.service import ConfluenceService

_PACKAGE = "serafima_confluence"
_MANIFEST = "resources/ui.toml"

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "confluence_page_read",
        "description": "Прочитать страницу Confluence по её числовому page_id (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string", "minLength": 1, "maxLength": 20}
            },
            "required": ["page_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "confluence_search",
        "description": "Найти страницы Confluence по тексту и опциональному ключу пространства (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "space": {"type": "string", "minLength": 1, "maxLength": 32},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
)


class ConfluencePlugin:
    api_version = "0.1"
    plugin_id = "serafima.integration.confluence"
    requires: dict[str, str] = {}

    def __init__(
        self,
        config: ConfluenceConfig,
        env: PluginEnv,
        *,
        requires: dict[str, str] | None = None,
        memory_ledger: MemoryLedgerClient | None = None,
    ) -> None:
        self._config = config
        self._env = env
        if requires is not None:
            self.requires = dict(requires)
        self._connection_store = (
            ManagedConfluenceConnectionStore(
                connection_directory(config.connection_dir_env)
            )
            if config.connection_dir_env is not None
            else None
        )
        self._client = ConfluenceHttpClient(config, None)
        self._service = ConfluenceService(
            config,
            self._client,
            connection_store=self._connection_store,
            memory_ledger=memory_ledger,
        )
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {
                "confluence_page_read": lambda args, ctx: self._service.get_page(
                    args, ctx
                ),
                "confluence_search": lambda args, _ctx: self._service.search(args),
            },
            unknown_tool_message="Неизвестный инструмент Confluence",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "confluence.page.get.v1": self._get_page,
            "confluence.search.v1": self._search,
            "confluence.connection.status.v1": self._connection_status,
            "confluence.connection.check.v1": self._check_connection,
            "confluence.settings.update.v1": self._update_settings,
            "confluence.settings.request.v1": self._lookup_settings_request,
            **self._tools.provides_entries(),
        }

    async def open(self) -> None:
        if self._connection_store is not None:
            snap = self._connection_store.snapshot()
            self._client.configure_runtime(snap.base_url, snap.token, snap.ca_file)
        elif self._config.token_env is not None:
            token = load_token(self._config.token_env, allow_missing=True)
            self._client.set_token(token)
        try:
            await self._client.open()
        except ServiceError:
            pass

    async def close(self) -> None:
        await self._client.close()

    async def _get_page(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.get_page(payload, context)

    async def _search(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.search(payload)

    async def _connection_status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.connection_status(payload)

    async def _check_connection(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.check_connection(payload)

    async def _update_settings(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.update_settings(payload)

    async def _lookup_settings_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.lookup_settings_request(payload)


def create(config: JsonObject, env: PluginEnv) -> ConfluencePlugin:
    return ConfluencePlugin(parse_config(config), env)


create_assistant = create


def create_with_memory(config: JsonObject, env: PluginEnv) -> ConfluencePlugin:
    async def append_memory(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("memory_append", payload, context)

    ledger = MemoryLedgerClient(append=append_memory)
    return ConfluencePlugin(
        parse_config(config),
        env,
        requires={"memory_append": "memory.ledger.append.v1"},
        memory_ledger=ledger,
    )


create_assistant_with_memory = create_with_memory
