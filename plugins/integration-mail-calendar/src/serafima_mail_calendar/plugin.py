"""Plugin entrypoint and runtime lifecycle for serafima.integration.mail_calendar."""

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
from serafima_plugin_sdk.clients.memory import MemoryEngineClient, MemoryLedgerClient
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_mail_calendar.caldav_client import CalDavClient
from serafima_mail_calendar.connection import (
    ManagedMailCalendarConnectionStore,
    connection_directory,
)
from serafima_mail_calendar.contracts import (
    MailCalendarConfig,
    load_secret,
    parse_config,
)
from serafima_mail_calendar.imap_client import ImapReadOnlyClient
from serafima_mail_calendar.service import MailCalendarService, PluginCaller
from serafima_mail_calendar.store import MailCalendarStore

_PACKAGE = "serafima_mail_calendar"
_MANIFEST = "resources/ui.toml"
_PENDING_SECRET_RECHECK_SECONDS = 5.0

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "calendar_events_list",
        "description": "Показать ближайшие события календаря CalDAV (только чтение) с опциональным контекстом из памяти.",
        "input_schema": {
            "type": "object",
            "properties": {
                "hours_ahead": {"type": "integer", "minimum": 1, "maximum": 168},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "include_memory_context": {"type": "boolean"},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_search",
        "description": "Найти письма в почтовом ящике IMAP по теме, отправителю или флагу непрочитанных (строго только чтение, письма не помечаются прочитанными).",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "sender": {"type": "string", "minLength": 1, "maxLength": 256},
                "unseen_only": {"type": "boolean"},
                "folder": {"type": "string", "minLength": 1, "maxLength": 256},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
    {
        "name": "mail_read",
        "description": "Прочитать содержимое письма IMAP по его UID (строго только чтение через BODY.PEEK, статус непрочитанного не меняется).",
        "input_schema": {
            "type": "object",
            "properties": {
                "mailbox_ref": {
                    "type": "string",
                    "description": "Идентификатор папки из результата mail_search или карточки",
                    "pattern": "^[a-f0-9]{64}$",
                },
                "uid": {"type": "string", "minLength": 1, "maxLength": 20},
                "folder": {"type": "string", "minLength": 1, "maxLength": 256},
                "max_chars": {"type": "integer", "minimum": 100, "maximum": 16000},
            },
            "required": ["uid", "mailbox_ref"],
            "additionalProperties": False,
        },
    },
)


class MailCalendarPlugin:
    api_version = "0.1"
    plugin_id = "serafima.integration.mail_calendar"
    requires: dict[str, str] = {}

    def __init__(
        self,
        config: MailCalendarConfig,
        env: PluginEnv,
        *,
        with_suggestions: bool = False,
        with_memory: bool = False,
        with_context: bool = False,
    ) -> None:
        self._config = config
        self._env = env
        self._store = MailCalendarStore(env.state_dir)
        self._connection_store = (
            ManagedMailCalendarConnectionStore(
                connection_directory(config.connection_dir_env)
            )
            if config.connection_dir_env is not None
            else None
        )
        self._caldav_client = CalDavClient(config)
        self._imap_client = ImapReadOnlyClient(config)
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None

        requires: dict[str, str] = {}
        publish: PluginCaller | None = None
        task_cb: PluginCaller | None = None
        reconcile_cb: PluginCaller | None = None
        if with_suggestions:
            requires.update(
                {
                    "suggestions_publish": "suggestions.publish.v1",
                    "suggestions_task": "suggestions.task.v1",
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

            async def call_reconcile(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("suggestions_reconcile", payload, context)

            publish = call_publish
            task_cb = call_task
            reconcile_cb = call_reconcile

        context_cb: PluginCaller | None = None
        if with_context:
            requires["company_context"] = "context.resolve.v1"

            async def call_company_context(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("company_context", payload, context)

            context_cb = call_company_context

        memory_ledger: MemoryLedgerClient | None = None
        memory_engine: MemoryEngineClient | None = None
        if with_memory:
            requires.update(
                {
                    "memory_append": "memory.ledger.append.v1",
                    "memory_query": "memory.engine.query.v1",
                }
            )

            async def call_memory_append(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("memory_append", payload, context)

            async def call_memory_query(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call("memory_query", payload, context)

            memory_ledger = MemoryLedgerClient(append=call_memory_append)
            memory_engine = MemoryEngineClient(query=call_memory_query)

        self.requires = requires
        self._service = MailCalendarService(
            config,
            self._caldav_client,
            self._imap_client,
            self._store,
            connection_store=self._connection_store,
            on_config_changed=self._signal_wake,
            suggestions_publish=publish,
            suggestions_task=task_cb,
            suggestions_reconcile=reconcile_cb,
            company_context=context_cb,
            memory_ledger=memory_ledger,
            memory_engine=memory_engine,
        )
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {
                "calendar_events_list": lambda args, ctx: self._service.list_events(
                    args, ctx
                ),
                "mail_search": lambda args, _ctx: self._service.mail_search(args),
                "mail_read": lambda args, _ctx: self._service.mail_read(args),
            },
            unknown_tool_message="Неизвестный инструмент почты и календаря",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "mail_calendar.events.list.v1": self._events_list,
            "mail_calendar.mail.search.v1": self._mail_search,
            "mail_calendar.mail.read.v1": self._mail_read,
            "mail_calendar.poll.v1": self._poll,
            "mail_calendar.status.v1": self._status,
            "mail_calendar.connection.status.v1": self._connection_status,
            "mail_calendar.connection.check.v1": self._check_connection,
            "mail_calendar.settings.update.v1": self._update_settings,
            "mail_calendar.settings.request.v1": self._lookup_settings_request,
            "mail_calendar.command.request.v1": self._lookup_request,
            **self._tools.provides_entries(),
        }

    def _signal_wake(self) -> None:
        if self._wake_event is not None:
            self._wake_event.set()

    async def open(self) -> None:
        self._store.open()
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        if self._connection_store is not None:
            snap = self._connection_store.snapshot()
            self._caldav_client.configure_runtime(
                caldav_url=snap.caldav_url,
                username=snap.caldav_username,
                password=snap.caldav_password,
                ca_file=snap.ca_file,
            )
            self._imap_client.configure_runtime(
                host=snap.imap_host,
                port=snap.imap_port,
                use_ssl=snap.imap_use_ssl,
                username=snap.imap_username,
                password=snap.imap_password,
                default_folder=snap.imap_folder,
                ca_file=snap.ca_file,
            )
        elif self._config.secret_env is not None:
            secret = load_secret(self._config.secret_env, allow_missing=True)
            self._service.set_static_secret(secret)
        try:
            await self._caldav_client.open()
        except ServiceError:
            pass

    async def run(self) -> None:
        stop_event = self._stop_event
        wake_event = self._wake_event
        if stop_event is None or wake_event is None:
            return
        loop = asyncio.get_running_loop()
        next_poll_at = 0.0
        last_seen_rev: tuple[str, str] | None = None
        recheck_secret = False
        while not stop_event.is_set():
            was_woken = wake_event.is_set()
            wake_event.clear()
            now = loop.time()
            caldav_ready = False
            imap_ready = False
            current_rev: tuple[str, str] | None = None
            try:
                if self._connection_store is not None:
                    snap = self._connection_store.snapshot()
                    interval = snap.poll_interval_seconds
                    caldav_ready = bool(
                        snap.caldav_enabled
                        and snap.caldav_url
                        and snap.caldav_username
                        and snap.caldav_password
                    )
                    imap_ready = bool(
                        snap.imap_enabled
                        and snap.imap_host
                        and snap.imap_username
                        and snap.imap_password
                    )
                    configured = caldav_ready or imap_ready
                    has_endpoint = bool(
                        (
                            snap.caldav_enabled
                            and snap.caldav_url
                            and snap.caldav_username
                        )
                        or (snap.imap_enabled and snap.imap_host and snap.imap_username)
                    )
                    rev = (snap.token_revision, snap.settings_revision)
                    current_rev = rev
                    self._service.reconcile_auth_revision(rev)
                    caldav_paused = caldav_ready and (
                        self._service.is_channel_auth_paused("caldav", rev)
                    )
                    imap_paused = imap_ready and (
                        self._service.is_channel_auth_paused("imap", rev)
                    )
                    rev_changed = last_seen_rev is not None and rev != last_seen_rev
                    if rev_changed:
                        recheck_secret = False
                    last_seen_rev = rev
                    any_runnable = (caldav_ready and not caldav_paused) or (
                        imap_ready and not imap_paused
                    )
                    any_auth_paused = caldav_paused or imap_paused
                    awaiting_secret = bool(
                        interval > 0
                        and has_endpoint
                        and (not configured or any_auth_paused or recheck_secret)
                    )
                else:
                    runtime = self._service._sync_runtime()
                    interval = runtime.poll_interval_seconds
                    caldav_ready = runtime.caldav_configured
                    imap_ready = runtime.imap_configured
                    configured = caldav_ready or imap_ready
                    rev = runtime.auth_revision
                    current_rev = rev
                    caldav_paused = caldav_ready and (
                        self._service.is_channel_auth_paused("caldav", rev)
                    )
                    imap_paused = imap_ready and (
                        self._service.is_channel_auth_paused("imap", rev)
                    )
                    rev_changed = last_seen_rev is not None and rev != last_seen_rev
                    last_seen_rev = rev
                    any_runnable = (caldav_ready and not caldav_paused) or (
                        imap_ready and not imap_paused
                    )
                    any_auth_paused = caldav_paused or imap_paused
                    awaiting_secret = False
            except (ServiceError, OSError, sqlite3.Error):
                interval = 0
                configured = False
                any_runnable = False
                any_auth_paused = False
                rev_changed = False
                awaiting_secret = True
                current_rev = last_seen_rev

            due = was_woken or rev_changed or now >= next_poll_at
            if interval > 0 and any_runnable and due:
                try:
                    await self._service.poll_once({}, None, respect_auth_pause=True)
                    recheck_secret = False
                except ServiceError as exc:
                    recheck_secret = exc.code in {
                        "caldav_not_configured",
                        "imap_not_configured",
                    }
                except (OSError, sqlite3.Error):
                    recheck_secret = True
                next_poll_at = loop.time() + float(interval)
                if current_rev is not None:
                    caldav_paused = caldav_ready and (
                        self._service.is_channel_auth_paused("caldav", current_rev)
                    )
                    imap_paused = imap_ready and (
                        self._service.is_channel_auth_paused("imap", current_rev)
                    )
                    any_runnable = (caldav_ready and not caldav_paused) or (
                        imap_ready and not imap_paused
                    )
                    any_auth_paused = caldav_paused or imap_paused
                if self._connection_store is not None and (
                    any_auth_paused or recheck_secret
                ):
                    awaiting_secret = True
            elif interval > 0 and not configured:
                next_poll_at = 0.0

            stop_wait = asyncio.create_task(stop_event.wait())
            wake_wait = asyncio.create_task(wake_event.wait())
            try:
                remaining = max(0.0, next_poll_at - loop.time())
                if awaiting_secret:
                    timeout: float | None = (
                        min(remaining, _PENDING_SECRET_RECHECK_SECONDS)
                        if interval > 0 and any_runnable
                        else _PENDING_SECRET_RECHECK_SECONDS
                    )
                elif interval > 0 and any_runnable:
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
        await self._caldav_client.close()
        self._store.close()

    async def _events_list(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.list_events(payload, context)

    async def _mail_search(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.mail_search(payload)

    async def _mail_read(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.mail_read(payload)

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


def create(config: JsonObject, env: PluginEnv) -> MailCalendarPlugin:
    return MailCalendarPlugin(parse_config(config), env, with_suggestions=False)


def create_assistant(config: JsonObject, env: PluginEnv) -> MailCalendarPlugin:
    return MailCalendarPlugin(parse_config(config), env, with_suggestions=True)


def create_assistant_with_memory(
    config: JsonObject, env: PluginEnv
) -> MailCalendarPlugin:
    return MailCalendarPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
    )


def create_assistant_with_context(
    config: JsonObject, env: PluginEnv
) -> MailCalendarPlugin:
    return MailCalendarPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_context=True,
    )


def create_assistant_with_context_and_memory(
    config: JsonObject, env: PluginEnv
) -> MailCalendarPlugin:
    return MailCalendarPlugin(
        parse_config(config),
        env,
        with_suggestions=True,
        with_memory=True,
        with_context=True,
    )
