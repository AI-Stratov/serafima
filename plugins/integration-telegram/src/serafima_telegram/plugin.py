"""Plugin entrypoint and runtime lifecycle for serafima.integration.telegram."""

from __future__ import annotations

import asyncio
import sqlite3

from serafima_plugin_api import (
    CallContext,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import load_ui_package
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_telegram.client import TelegramReadOnlyReader, TelethonReadOnlyClient
from serafima_telegram.connection import (
    ManagedTelegramConnectionStore,
    connection_directory,
)
from serafima_telegram.contracts import (
    TelegramConfig,
    load_env_secret,
    parse_config,
    parse_session_secret,
)
from serafima_telegram.service import PluginCaller, TelegramService
from serafima_telegram.store import TelegramStore

_PACKAGE = "serafima_telegram"
_MANIFEST = "resources/ui.toml"
_PENDING_TOKEN_RECHECK_SECONDS = 5.0

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "telegram_chat_digest",
        "description": (
            "Прочитать дайджест последних сообщений из разрешённых чатов "
            "Telegram (только чтение, строго по allowlist)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chat_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "telegram_search",
        "description": (
            "Найти сообщения строго внутри разрешённых чатов Telegram по тексту "
            "(только чтение)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "chat_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
)


class TelegramPlugin:
    api_version = "0.1"
    plugin_id = "serafima.integration.telegram"
    requires: dict[str, str] = {}

    def __init__(
        self,
        config: TelegramConfig,
        env: PluginEnv,
        *,
        with_suggestions: bool = False,
        with_memory: bool = False,
        client: TelegramReadOnlyReader | None = None,
    ) -> None:
        self._config = config
        self._env = env
        self._store = TelegramStore(env.state_dir)
        self._connection_store = (
            ManagedTelegramConnectionStore(
                connection_directory(config.connection_dir_env)
            )
            if config.connection_dir_env is not None
            else None
        )
        self._client: TelegramReadOnlyReader = (
            client if client is not None else TelethonReadOnlyClient()
        )
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None

        requires: dict[str, str] = {}
        publish: PluginCaller | None = None
        task_cb: PluginCaller | None = None
        if with_suggestions:
            requires.update(
                {
                    "suggestions_publish": "suggestions.publish.v1",
                    "suggestions_task": "suggestions.task.v1",
                }
            )

            async def call_publish(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("suggestions_publish", payload, context)

            async def call_task(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("suggestions_task", payload, context)

            publish = call_publish
            task_cb = call_task

        memory_ledger: MemoryLedgerClient | None = None
        if with_memory:
            requires["memory_append"] = "memory.ledger.append.v1"

            async def call_memory_append(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("memory_append", payload, context)

            memory_ledger = MemoryLedgerClient(append=call_memory_append)

        self.requires = requires
        self._service = TelegramService(
            config,
            self._client,
            self._store,
            state_dir=env.state_dir,
            connection_store=self._connection_store,
            on_config_changed=self._signal_wake,
            suggestions_publish=publish,
            suggestions_task=task_cb,
            memory_ledger=memory_ledger,
        )
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {
                "telegram_chat_digest": lambda args, _ctx: self._service.chat_digest(
                    args
                ),
                "telegram_search": lambda args, _ctx: self._service.search(args),
            },
            unknown_tool_message="Неизвестный инструмент Telegram",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "telegram.digest.v1": self._digest,
            "telegram.search.v1": self._search,
            "telegram.poll.v1": self._poll,
            "telegram.status.v1": self._status,
            "telegram.connection.status.v1": self._connection_status,
            "telegram.connection.check.v1": self._check_connection,
            "telegram.settings.update.v1": self._update_settings,
            "telegram.settings.request.v1": self._lookup_settings_request,
            "telegram.command.request.v1": self._lookup_request,
            **self._tools.provides_entries(),
        }

    def _signal_wake(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    async def open(self) -> None:
        self._store.open()
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        try:
            self._service._sync_runtime()
            await self._client.open()
        except ServiceError:
            pass

    async def run(self) -> None:
        stop_event = self._stop_event
        wake_event = self._wake_event
        if stop_event is None or wake_event is None:
            return
        loop = asyncio.get_running_loop()
        next_poll_at = 0.0
        last_token_rev: str | None = None
        recheck_token = False
        while not stop_event.is_set():
            was_woken = wake_event.is_set()
            wake_event.clear()
            now = loop.time()
            try:
                env_hash = (
                    load_env_secret(self._config.api_hash_env, allow_missing=True)
                    if self._config.api_hash_env is not None
                    else None
                )
                env_session = (
                    load_env_secret(self._config.session_string_env, allow_missing=True)
                    if self._config.session_string_env is not None
                    else None
                )
                if self._connection_store is not None:
                    snap = self._connection_store.snapshot()
                    creds = parse_session_secret(
                        snap.secret_payload,
                        fallback_api_hash=env_hash,
                        fallback_session_string=env_session,
                    )
                    interval = snap.poll_interval_seconds
                    session_ready = (
                        bool(creds.session_string)
                        if snap.session_backend == "sqlite"
                        else bool(snap.backend_dsn)
                    )
                    configured = bool(
                        (snap.api_id or self._config.api_id)
                        and creds.api_hash
                        and session_ready
                        and snap.allowed_chats
                    )
                    token_changed = (
                        bool(snap.secret_payload)
                        and last_token_rev is not None
                        and snap.token_revision != last_token_rev
                    )
                    awaiting_token = bool(
                        interval > 0
                        and snap.allowed_chats
                        and (not configured or recheck_token)
                    )
                    current_token_rev: str | None = snap.token_revision
                else:
                    interval = self._config.poll_interval_seconds
                    session_ready = (
                        bool(env_session)
                        if self._config.session_backend == "sqlite"
                        else bool(self._config.backend_dsn)
                    )
                    configured = bool(
                        self._config.api_id
                        and env_hash
                        and session_ready
                        and self._config.allowed_chats
                    )
                    token_changed = False
                    awaiting_token = False
                    current_token_rev = None
            except (ServiceError, OSError, sqlite3.Error):
                interval = 0
                configured = False
                token_changed = False
                awaiting_token = True
                current_token_rev = last_token_rev

            due = was_woken or token_changed or now >= next_poll_at
            if interval > 0 and configured and due:
                last_token_rev = current_token_rev
                try:
                    await self._service.poll_once({}, None)
                    recheck_token = False
                except ServiceError as exc:
                    recheck_token = exc.code in {
                        "telegram_auth_failed",
                        "telegram_not_configured",
                        "telegram_backend_unavailable",
                    }
                except (OSError, sqlite3.Error):
                    recheck_token = True
                next_poll_at = loop.time() + float(interval)
                if recheck_token and self._connection_store is not None:
                    awaiting_token = True
            elif interval > 0 and not configured:
                last_token_rev = current_token_rev
                next_poll_at = 0.0

            stop_wait = asyncio.create_task(stop_event.wait())
            wake_wait = asyncio.create_task(wake_event.wait())
            try:
                remaining = max(0.0, next_poll_at - loop.time())
                if awaiting_token:
                    timeout: float | None = (
                        min(remaining, _PENDING_TOKEN_RECHECK_SECONDS)
                        if interval > 0 and configured
                        else _PENDING_TOKEN_RECHECK_SECONDS
                    )
                elif interval > 0 and configured:
                    timeout = remaining
                else:
                    timeout = None
                await asyncio.wait(
                    {stop_wait, wake_wait},
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                pending = [task for task in (stop_wait, wake_wait) if not task.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

    async def close(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
            self._stop_event = None
        if self._wake_event is not None:
            self._wake_event.set()
            self._wake_event = None
        await self._client.close()
        self._store.close()

    async def _digest(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.chat_digest(payload)

    async def _search(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.search(payload)

    async def _poll(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.poll_once(payload, context)

    async def _status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.status(payload)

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

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.lookup_request(payload)


def create(config: JsonObject, env: PluginEnv) -> TelegramPlugin:
    return TelegramPlugin(parse_config(config), env, with_suggestions=False)


def create_assistant(config: JsonObject, env: PluginEnv) -> TelegramPlugin:
    return TelegramPlugin(parse_config(config), env, with_suggestions=True)


def create_assistant_with_memory(config: JsonObject, env: PluginEnv) -> TelegramPlugin:
    return TelegramPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
    )
