"""Plugin entrypoint and runtime lifecycle for serafima.integration.sentry."""

from __future__ import annotations

import asyncio
import sqlite3

from serafima_plugin_api import CallContext, JsonObject, PluginEnv, ServiceError
from serafima_plugin_sdk import load_ui_package
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_sentry.connection import (
    ManagedSentryConnectionStore,
    connection_directory,
)
from serafima_sentry.contracts import SentryConfig, load_token, parse_config
from serafima_sentry.http_client import SentryHttpClient
from serafima_sentry.service import PluginCaller, SentryService
from serafima_sentry.store import SentryStore

_PACKAGE = "serafima_sentry"
_MANIFEST = "resources/ui.toml"
_PENDING_TOKEN_RECHECK_SECONDS = 5.0

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "sentry_issues_list",
        "description": "Получить список проблем (issues) Sentry по организации, проекту и фильтру (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "organization": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                },
                "project": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                },
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 500,
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "sentry_issue_get",
        "description": "Прочитать детали проблемы (issue) Sentry по issue_id (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "issue_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                }
            },
            "required": ["issue_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sentry_event_latest",
        "description": "Получить последнее событие (latest event), стектрейс и теги проблемы Sentry по issue_id (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "issue_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 64,
                }
            },
            "required": ["issue_id"],
            "additionalProperties": False,
        },
    },
)


class SentryPlugin:
    api_version = "0.1"
    plugin_id = "serafima.integration.sentry"
    requires: dict[str, str] = {}

    def __init__(
        self,
        config: SentryConfig,
        env: PluginEnv,
        *,
        with_suggestions: bool = False,
        with_memory: bool = False,
        with_context: bool = False,
    ) -> None:
        self._config = config
        self._env = env
        self._store = SentryStore(env.state_dir)
        self._connection_store = (
            ManagedSentryConnectionStore(
                connection_directory(config.connection_dir_env)
            )
            if config.connection_dir_env is not None
            else None
        )
        self._client = SentryHttpClient(config, None)
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None

        requires: dict[str, str] = {}
        publish: PluginCaller | None = None
        task_cb: PluginCaller | None = None
        resolve_cb: PluginCaller | None = None
        reconcile_cb: PluginCaller | None = None
        if with_suggestions:
            requires.update(
                {
                    "suggestions_publish": "suggestions.publish.v1",
                    "suggestions_task": "suggestions.task.v1",
                    "suggestions_resolve": "suggestions.resolve_dedupe.v1",
                    "suggestions_reconcile": "suggestions.reconcile_source.v1",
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

            async def call_resolve(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("suggestions_resolve", payload, context)

            async def call_reconcile(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("suggestions_reconcile", payload, context)

            publish = call_publish
            task_cb = call_task
            resolve_cb = call_resolve
            reconcile_cb = call_reconcile

        context_cb: PluginCaller | None = None
        critic_model_cb: PluginCaller | None = None
        if with_context:
            requires.update(
                {
                    "company_context": "context.resolve.v1",
                    "critic_model": "model.complete.v0",
                }
            )

            async def call_company_context(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("company_context", payload, context)

            async def call_critic_model(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("critic_model", payload, context)

            context_cb = call_company_context
            critic_model_cb = call_critic_model

        memory_ledger: MemoryLedgerClient | None = None
        if with_memory:
            requires["memory_append"] = "memory.ledger.append.v1"

            async def call_memory_append(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("memory_append", payload, context)

            memory_ledger = MemoryLedgerClient(append=call_memory_append)

        self.requires = requires
        self._service = SentryService(
            config,
            self._client,
            self._store,
            connection_store=self._connection_store,
            on_config_changed=self._signal_wake,
            suggestions_publish=publish,
            suggestions_task=task_cb,
            suggestions_resolve=resolve_cb,
            suggestions_reconcile=reconcile_cb,
            company_context=context_cb,
            critic_model=critic_model_cb,
            memory_ledger=memory_ledger,
        )
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {
                "sentry_issues_list": lambda args, _ctx: self._service.list_issues(
                    args
                ),
                "sentry_issue_get": lambda args, _ctx: self._service.get_issue(args),
                "sentry_event_latest": lambda args, _ctx: self._service.get_latest_event(
                    args
                ),
            },
            unknown_tool_message="Неизвестный инструмент Sentry",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "sentry.issues.list.v1": self._list_issues,
            "sentry.issue.get.v1": self._get_issue,
            "sentry.event.latest.v1": self._get_latest_event,
            "sentry.issue.update.v1": self._update_issue,
            "sentry.poll.v1": self._poll,
            "sentry.status.v1": self._status,
            "sentry.connection.status.v1": self._connection_status,
            "sentry.connection.check.v1": self._check_connection,
            "sentry.settings.update.v1": self._update_settings,
            "sentry.settings.request.v1": self._lookup_settings_request,
            "sentry.command.request.v1": self._lookup_request,
            **self._tools.provides_entries(),
        }

    def _signal_wake(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    async def open(self) -> None:
        self._store.open()
        self._service.open_action_gate()
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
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
                if self._connection_store is not None:
                    snap = self._connection_store.snapshot()
                    interval = snap.poll_interval_seconds
                    configured = bool(
                        snap.base_url and snap.token and snap.organization
                    )
                    token_changed = (
                        bool(snap.token)
                        and last_token_rev is not None
                        and snap.token_revision != last_token_rev
                    )
                    awaiting_token = bool(
                        interval > 0
                        and snap.base_url
                        and snap.organization
                        and (not snap.token or recheck_token)
                    )
                    current_token_rev: str | None = snap.token_revision
                else:
                    interval = self._config.poll_interval_seconds
                    configured = bool(
                        self._config.base_url
                        and self._client.has_token
                        and self._config.organization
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
                        "sentry_auth_failed",
                        "sentry_access_denied",
                        "sentry_auth_redirect",
                        "sentry_not_configured",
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
        self._service.close_action_gate()
        self._store.close()

    async def _list_issues(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.list_issues(payload)

    async def _get_issue(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.get_issue(payload)

    async def _get_latest_event(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.get_latest_event(payload)

    async def _update_issue(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.update_issue(payload, context)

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


def create(config: JsonObject, env: PluginEnv) -> SentryPlugin:
    return SentryPlugin(parse_config(config), env, with_suggestions=False)


def create_assistant(config: JsonObject, env: PluginEnv) -> SentryPlugin:
    return SentryPlugin(parse_config(config), env, with_suggestions=True)


def create_assistant_with_memory(config: JsonObject, env: PluginEnv) -> SentryPlugin:
    return SentryPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
    )


def create_assistant_with_context(config: JsonObject, env: PluginEnv) -> SentryPlugin:
    return SentryPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_context=True,
    )


def create_assistant_with_context_and_memory(
    config: JsonObject, env: PluginEnv
) -> SentryPlugin:
    return SentryPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
        with_context=True,
    )
