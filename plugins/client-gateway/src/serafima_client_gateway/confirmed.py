"""Confirmed directory reads with bounded checks of bound owners."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from typing import TypeVar, cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import (
    AssistantDirectoryClient,
    WorkspaceDirectoryClient,
    parse_directory_snapshot,
)

from .confirmed_store import ConfirmedDirectoryStore
from .directory import IssuedDirectory, assistant_provider, parse_directory

T = TypeVar("T")
CHECK_SECONDS = 1.0


class _Expired(Exception):
    pass


async def _within(deadline: float, operation: Callable[[], Awaitable[T]]) -> T:
    if asyncio.get_running_loop().time() >= deadline:
        raise _Expired()
    timeout = asyncio.timeout_at(deadline)
    owner_timeout = False
    try:
        async with timeout:
            try:
                result = await operation()
            except TimeoutError:
                owner_timeout = True
                raise
            if asyncio.get_running_loop().time() >= deadline:
                raise _Expired()
            return result
    except TimeoutError as exc:
        if timeout.expired() and not owner_timeout:
            raise _Expired() from exc
        raise


class ConfirmedDirectory:
    def __init__(self, env: PluginEnv, authority: JsonObject) -> None:
        self._env = env
        self.store = ConfirmedDirectoryStore(env.state_dir, env.instance_id, authority)
        self._lock = asyncio.Lock()
        self._checked = False
        self.failed = asyncio.Event()
        self._assistant = AssistantDirectoryClient(
            self._caller("assistant_directory_check"),
            expected_provider=cast(
                str,
                cast(JsonObject, authority["scope"])["assistant_provider_instance_id"],
            ),
        )
        self._workspace = WorkspaceDirectoryClient(
            self._caller("workspace_directory_snapshot")
        )

    def _caller(self, alias):
        async def call(payload: JsonObject, context: CallContext | None) -> JsonObject:
            return await self._env.call(alias, payload, context)

        return call

    def open(self) -> None:
        self.store.open()

    def close(self) -> None:
        if self._lock.locked():
            raise ServiceError("directory_busy", "Дождитесь проверки подключения", {})
        self.store.close()
        self._checked = False

    def _bindings(self) -> None:
        scope = cast(JsonObject, self.store.authority["scope"])
        if assistant_provider(self._env) != scope["assistant_provider_instance_id"]:
            raise ConfigError("Каталог относится к другому ассистенту")
        instances = cast(
            list[JsonObject], self._env.composition().to_json()["instances"]
        )
        own = next(
            item for item in instances if item["instance_id"] == self._env.instance_id
        )
        bindings = cast(JsonObject, own["bindings"])
        if (
            bindings.get("assistant_directory_check")
            != scope["assistant_provider_instance_id"]
            or bindings.get("workspace_directory_snapshot")
            != scope["issuer_instance_id"]
        ):
            raise ConfigError("Не совпадает источник подтверждённого каталога")

    def _authority(self, body: JsonObject) -> None:
        if any(body[key] != value for key, value in self.store.authority.items()):
            self.store.quarantine("directory_authority_mismatch")
            raise ConfigError("Подключение относится к другому состоянию")

    async def _check_assistant(self, snapshot, context, deadline):
        body = parse_directory_snapshot(snapshot)
        self._authority(body)
        rows = cast(
            list[JsonObject], cast(JsonObject, body["directory"])["conversations"]
        )
        reply = await _within(
            deadline,
            lambda: self._assistant.check(
                {"conversation_refs": [row["conversation_ref"] for row in rows]},
                context,
            ),
        )
        if (
            reply["scope_sha256"] != self.store.authority["scope_sha256"]
            or reply["assistant_generation"]
            != self.store.authority["assistant_generation"]
            or reply["missing_conversation_ids"]
        ):
            self.store.quarantine("directory_authority_mismatch")
            raise ConfigError("Не подтверждена принадлежность истории разговоров")

    async def _check_source(self, context, deadline):
        source_id = cast(JsonObject, self.store.authority["scope"])[
            "issuer_instance_id"
        ]
        instances = cast(
            list[JsonObject], self._env.availability().to_json()["instances"]
        )
        source = next(
            (row for row in instances if row["instance_id"] == source_id), None
        )
        if source is None:
            raise ConfigError("Источник каталога отсутствует в составе")
        if source["status"] != "available":
            return
        try:
            candidate = await _within(
                deadline, lambda: self._workspace.snapshot({}, context)
            )
        except _Expired:
            return
        except ServiceError as exc:
            if exc.code in {
                "area_unavailable",
                "instance_unavailable",
                "unavailable",
                "workspace_store_error",
                "workspace_identity_mismatch",
            }:
                return
            raise
        body = parse_directory_snapshot(candidate)
        self._authority(body)
        previous = self.store.read()
        old = parse_directory_snapshot(previous)
        before = cast(JsonObject, old["directory"])
        after = cast(JsonObject, body["directory"])
        before_rev = int(cast(str, before["resource_revision"])[2:])
        after_rev = int(cast(str, after["resource_revision"])[2:])
        old_ids = {
            cast(JsonObject, row["conversation_ref"])["conversation_id"]
            for row in cast(list[JsonObject], before["conversations"])
        }
        new_ids = {
            cast(JsonObject, row["conversation_ref"])["conversation_id"]
            for row in cast(list[JsonObject], after["conversations"])
        }
        if after_rev < before_rev or not old_ids <= new_ids:
            self.store.quarantine("stale_directory")
            raise ConfigError("Источник каталога требует восстановления")
        if after_rev == before_rev and candidate != previous:
            self.store.quarantine("directory_authority_mismatch")
            raise ConfigError("Источник изменил подтверждённую версию каталога")

    async def read(self, context: CallContext | None = None) -> IssuedDirectory:
        acquired = False
        deadline = asyncio.get_running_loop().time() + CHECK_SECONDS

        async def acquire():
            nonlocal acquired
            await self._lock.acquire()
            acquired = True

        try:
            await _within(deadline, acquire)
            self._bindings()
            if not self._checked:
                await self._check_assistant(self.store.read(), context, deadline)
                await self._check_source(context, deadline)
                self._checked = True
            body = parse_directory_snapshot(self.store.read())
            return parse_directory(
                body["directory"],
                cast(
                    str,
                    cast(JsonObject, body["scope"])["assistant_provider_instance_id"],
                ),
            )
        except _Expired as exc:
            raise ServiceError(
                "directory_unavailable", "Не удалось подтвердить подключение", {}
            ) from exc
        except (ConfigError, sqlite3.Error, OSError):
            self.failed.set()
            raise
        finally:
            if acquired:
                self._lock.release()

    async def authorize(
        self, conversation_id: str, context: CallContext | None = None
    ) -> None:
        directory = await self.read(context)
        if conversation_id not in directory.conversation_ids:
            raise ServiceError(
                "not_found", "Разговор недоступен в этом подключении", {}
            )

    async def refresh(self, payload: JsonObject, context: CallContext) -> JsonObject:
        if payload != {}:
            raise ServiceError("bad_request", "Каталог не принимает параметры", {})
        acquired = False
        deadline = asyncio.get_running_loop().time() + CHECK_SECONDS

        async def acquire():
            nonlocal acquired
            await self._lock.acquire()
            acquired = True

        try:
            await _within(deadline, acquire)
            self._bindings()
            snapshot = await _within(
                deadline, lambda: self._workspace.snapshot({}, context)
            )
            await self._check_assistant(snapshot, context, deadline)
            try:
                ack = self.store.confirm(snapshot)
            except ServiceError as exc:
                if exc.code in {
                    "directory_authority_mismatch",
                    "stale_directory",
                    "directory_revision_conflict",
                }:
                    self.store.quarantine(
                        "stale_directory"
                        if exc.code == "stale_directory"
                        else "directory_authority_mismatch"
                    )
                    raise ConfigError(
                        "Подтверждённый каталог требует восстановления"
                    ) from exc
                raise
            self._checked = True
            return ack
        except _Expired as exc:
            raise ServiceError(
                "directory_unavailable", "Публикация каталога не подтверждена", {}
            ) from exc
        except (ConfigError, sqlite3.Error, OSError):
            self.failed.set()
            raise
        finally:
            if acquired:
                self._lock.release()
