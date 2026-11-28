"""Plugin entrypoint and runtime lifecycle for serafima.integration.jira."""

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

from serafima_jira.connection import ManagedJiraConnectionStore, connection_directory
from serafima_jira.contracts import JiraConfig, load_token, parse_config
from serafima_jira.http_client import JiraHttpClient
from serafima_jira.service import JiraService, PluginCaller
from serafima_jira.store import JiraStore

_PACKAGE = "serafima_jira"
_MANIFEST = "resources/ui.toml"
_PENDING_TOKEN_RECHECK_SECONDS = 5.0

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "jira_issue_get",
        "description": "Прочитать задачу Jira по ключу (например SIG-1692): статус, приоритет, описание и последние комментарии.",
        "input_schema": {
            "type": "object",
            "properties": {
                "issue_key": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 32,
                }
            },
            "required": ["issue_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "jira_search",
        "description": "Найти задачи Jira по JQL-запросу (только чтение).",
        "input_schema": {
            "type": "object",
            "properties": {
                "jql": {"type": "string", "minLength": 1, "maxLength": 2000},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["jql"],
            "additionalProperties": False,
        },
    },
)


class JiraPlugin:
    api_version = "0.1"
    plugin_id = "serafima.integration.jira"
    requires: dict[str, str] = {}

    def __init__(
        self,
        config: JiraConfig,
        env: PluginEnv,
        *,
        with_suggestions: bool = False,
        with_memory: bool = False,
        with_context: bool = False,
    ) -> None:
        self._config = config
        self._env = env
        self._store = JiraStore(env.state_dir)
        self._connection_store = (
            ManagedJiraConnectionStore(connection_directory(config.connection_dir_env))
            if config.connection_dir_env is not None
            else None
        )
        self._client = JiraHttpClient(config, None)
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
        self._service = JiraService(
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
                "jira_issue_get": lambda args, _ctx: self._service.get_issue(args),
                "jira_search": lambda args, _ctx: self._service.search(args),
            },
            unknown_tool_message="Неизвестный инструмент Jira",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "jira.issue.get.v1": self._get_issue,
            "jira.search.v1": self._search,
            "jira.issue.context.v1": self._issue_context,
            "jira.issue.comment.v1": self._add_comment,
            "jira.poll.v1": self._poll,
            "jira.status.v1": self._status,
            "jira.connection.status.v1": self._connection_status,
            "jira.connection.check.v1": self._check_connection,
            "jira.settings.update.v1": self._update_settings,
            "jira.settings.request.v1": self._lookup_settings_request,
            "jira.command.request.v1": self._lookup_request,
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
                    configured = bool(snap.base_url and snap.token and snap.poll_jql)
                    token_changed = (
                        bool(snap.token)
                        and last_token_rev is not None
                        and snap.token_revision != last_token_rev
                    )
                    awaiting_token = bool(
                        interval > 0
                        and snap.base_url
                        and snap.poll_jql
                        and (not snap.token or recheck_token)
                    )
                    current_token_rev: str | None = snap.token_revision
                else:
                    interval = self._config.poll_interval_seconds
                    configured = bool(
                        self._config.base_url
                        and self._client.has_token
                        and self._config.poll_jql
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
                        "jira_auth_failed",
                        "jira_access_denied",
                        "jira_auth_redirect",
                        "jira_not_configured",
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

    async def _get_issue(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.get_issue(payload)

    async def _search(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.search(payload)

    async def _issue_context(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.resolve_context(payload, context)

    async def _poll(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.poll_once(payload, context)

    async def _add_comment(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.add_comment(payload, context)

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


def create(config: JsonObject, env: PluginEnv) -> JiraPlugin:
    return JiraPlugin(parse_config(config), env, with_suggestions=False)


def create_assistant(config: JsonObject, env: PluginEnv) -> JiraPlugin:
    return JiraPlugin(parse_config(config), env, with_suggestions=True)


def create_assistant_with_memory(config: JsonObject, env: PluginEnv) -> JiraPlugin:
    return JiraPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
    )


def create_assistant_with_context(config: JsonObject, env: PluginEnv) -> JiraPlugin:
    return JiraPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_context=True,
    )


def create_assistant_with_context_and_memory(
    config: JsonObject, env: PluginEnv
) -> JiraPlugin:
    return JiraPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
        with_context=True,
    )
