"""Assistant-owned conversation authority and stopped-state preparation."""

from __future__ import annotations

import json
import fcntl
import os
import stat
from contextlib import contextmanager
from collections.abc import Iterator
import sqlite3
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json, json_copy

from .schema import DIRECTORY_TABLES, SCHEMA_V4, check_schema, migrate_v3
from .store import ConversationStore, StoreError, _immediate_transaction


def validate_authority(value: JsonObject, provider: str) -> JsonObject:
    from serafima_plugin_sdk import (
        directory_scope_sha256,
        validate_directory_generation,
        validate_directory_scope,
    )

    if set(value) != {"scope", "scope_sha256", "assistant_generation"}:
        raise ConfigError("Некорректная привязка хранилища разговоров")
    scope = validate_directory_scope(value["scope"], "authority.scope")
    if (
        value["scope_sha256"] != directory_scope_sha256(scope)
        or scope["assistant_provider_instance_id"] != provider
    ):
        raise ConfigError("Хранилище относится к другому подключению")
    validate_directory_generation(value["assistant_generation"], "assistant_generation")
    return json_copy(value)


def validate_existing_file(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ConfigError("Не найдено ожидаемое хранилище разговоров")
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm")):
        raise StoreError("Формат журнала хранилища не поддерживается")
    with path.open("rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
        raise StoreError("Формат хранилища разговоров не поддерживается")


def check_authority(connection: sqlite3.Connection, expected: JsonObject) -> None:
    row = connection.execute(
        "SELECT authority_json FROM directory_authority WHERE singleton=1"
    ).fetchone()
    if row is None or row[0] != canonical_json(expected):
        raise ConfigError("Хранилище разговоров относится к другому подключению")


def validate_observation(value: JsonObject | None) -> None:
    if not isinstance(value, dict) or set(value) != {
        "provider_instance_id",
        "status",
        "error",
    }:
        raise StoreError("Некорректное состояние дополнительного контекста")
    status = value["status"]
    if status not in {
        "available",
        "not_applicable",
        "unavailable",
        "omitted_limit",
        "legacy",
    }:
        raise StoreError("Неизвестное состояние дополнительного контекста")
    provider = value["provider_instance_id"]
    if provider is not None and (
        not isinstance(provider, str) or not provider or len(provider) > 64
    ):
        raise StoreError("Некорректный источник дополнительного контекста")
    if status in {"available", "unavailable", "omitted_limit"} and provider is None:
        raise StoreError("Не указан источник дополнительного контекста")
    if status == "legacy" and provider is not None:
        raise StoreError("Источник прежнего контекста не подтверждён")
    if status == "unavailable":
        error = value["error"]
        if (
            not isinstance(error, dict)
            or set(error) != {"code", "message"}
            or error["code"] != "unavailable"
            or not isinstance(error["message"], str)
            or not error["message"]
            or len(error["message"]) > 1000
        ):
            raise StoreError("Некорректная причина недоступности контекста")
    elif value["error"] is not None:
        raise StoreError("Неожиданная ошибка дополнительного контекста")


def check_conversations(store: ConversationStore, payload: JsonObject) -> JsonObject:
    from serafima_plugin_sdk import validate_assistant_directory_check_input

    request = validate_assistant_directory_check_input(payload, "input")
    expected = store.directory_authority
    if expected is None:
        raise ServiceError("unsupported", "Подтверждение подключения не настроено", {})
    check_authority(store._conn, expected)
    ids: list[str] = []
    for ref in cast(list[JsonObject], request["conversation_refs"]):
        if ref["provider_instance_id"] != store.provider_instance_id:
            raise ServiceError("scope_denied", "Другой источник разговора", {})
        ids.append(cast(str, ref["conversation_id"]))
    found = set()
    if ids:
        marks = ",".join("?" for _ in ids)
        found = {
            row[0]
            for row in store._conn.execute(
                f"SELECT conversation_id FROM conversations WHERE conversation_id IN ({marks})",
                ids,
            )
        }
    return {
        "scope_sha256": expected["scope_sha256"],
        "provider_instance_id": store.provider_instance_id,
        "assistant_generation": expected["assistant_generation"],
        "missing_conversation_ids": [item for item in ids if item not in found],
    }


def _prepare_directory_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    *,
    fresh: bool,
) -> JsonObject:
    if not state_dir.is_absolute():
        raise ConfigError("Нужен абсолютный путь к хранилищу разговоров")
    authority = validate_authority(authority, provider_instance_id)
    path = state_dir / "conversation.sqlite3"
    if path.is_symlink():
        raise ConfigError("Хранилище разговоров не должно быть ссылкой")
    if path.exists():
        validate_existing_file(path)
        from serafima_plugin_sdk import sqlite_recovery_copy

        with sqlite_recovery_copy(path) as probe:
            version = probe.execute("PRAGMA user_version").fetchone()[0]
            if version not in (3, 4, 5):
                raise StoreError("Подготовка не поддерживает эту версию разговоров")
            check_schema(probe, version)
            checked = ConversationStore.__new__(ConversationStore)
            checked.provider_instance_id = provider_instance_id
            checked.directory_authority = authority
            checked._conn = probe
            if version == 5:
                check_authority(probe, authority)
            checked._validate(version)
    elif not fresh:
        raise ConfigError("Не найдено ожидаемое хранилище разговоров")
    else:
        descriptor = os.open(
            path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        os.close(descriptor)
    connection = sqlite3.connect(
        path.as_uri() + "?mode=rw", uri=True, isolation_level=None
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA synchronous=FULL")
    store = ConversationStore.__new__(ConversationStore)
    store.provider_instance_id = provider_instance_id
    store.directory_authority = authority
    store._conn = connection
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 5:
            check_authority(connection, authority)
            store._validate(5)
        else:
            if version == 3 and not fresh:
                migrate_v3(connection, store._validate)
                version = 4
            with _immediate_transaction(connection):
                if version == 0 and fresh:
                    if connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1"
                    ).fetchone():
                        raise StoreError("Хранилище не пусто")
                    for statement in SCHEMA_V4:
                        connection.execute(statement)
                    connection.execute("PRAGMA user_version=4")
                    scope = cast(JsonObject, authority["scope"])
                    connection.execute(
                        "INSERT INTO conversations(conversation_id) VALUES(?)",
                        (scope["default_conversation_id"],),
                    )
                elif version != 4 or fresh:
                    raise StoreError("Версия хранилища не соответствует подготовке")
                store._validate(4)
                default_id = cast(JsonObject, authority["scope"])[
                    "default_conversation_id"
                ]
                if not store.conversation_exists(cast(str, default_id)):
                    raise ConfigError("В хранилище нет основного разговора")
                for statement in DIRECTORY_TABLES:
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO directory_authority(singleton,authority_json) VALUES(1,?)",
                    (canonical_json(authority),),
                )
                legacy = canonical_json(
                    {"provider_instance_id": None, "status": "legacy", "error": None}
                )
                for row in connection.execute("SELECT turn_id,body_json FROM turns"):
                    if (
                        json.loads(row["body_json"])["context_materialization"]
                        is not None
                    ):
                        connection.execute(
                            "INSERT INTO context_enrichment(turn_id,observation_json) VALUES(?,?)",
                            (row["turn_id"], legacy),
                        )
                connection.execute("PRAGMA user_version=5")
                check_schema(connection, 5)
                store._validate(5)
        return check_conversations(store, {"conversation_refs": []})
    finally:
        connection.close()


def _inspect_directory_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    request: JsonObject,
) -> JsonObject:
    from serafima_plugin_sdk import sqlite_recovery_copy

    authority = validate_authority(authority, provider_instance_id)
    path = state_dir / "conversation.sqlite3"
    validate_existing_file(path)
    with sqlite_recovery_copy(path) as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] != 5:
            raise StoreError("Требуется подготовить хранилище разговоров")
        check_schema(connection, 5)
        check_authority(connection, authority)
        store = ConversationStore.__new__(ConversationStore)
        store.provider_instance_id = provider_instance_id
        store.directory_authority = authority
        store._conn = connection
        store._validate(5)
        return check_conversations(store, request)


def open_directory_lease(state_dir: Path, *, create: bool) -> int:
    if not state_dir.is_absolute() or ".." in state_dir.parts:
        raise ConfigError("Нужен абсолютный каталог разговоров")
    for ancestor in (state_dir, *state_dir.parents):
        if ancestor.is_symlink() or (ancestor.exists() and not ancestor.is_dir()):
            raise ConfigError("Каталог разговоров недоступен")
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_CREAT if create else 0)
    descriptor = os.open(state_dir / "conversation.lock", flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise ConfigError("Не подтверждён владелец разговоров")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


@contextmanager
def directory_lease(state_dir: Path, *, create: bool) -> Iterator[None]:
    descriptor = open_directory_lease(state_dir, create=create)
    try:
        yield
    finally:
        os.close(descriptor)


def inspect_directory_state(
    state_dir: Path,
    provider_instance_id: str,
    authority: JsonObject,
    request: JsonObject,
) -> JsonObject:
    validate_existing_file(state_dir / "conversation.sqlite3")
    with directory_lease(state_dir, create=False):
        return _inspect_directory_state(
            state_dir, provider_instance_id, authority, request
        )


def prepare_directory_state(
    state_dir: Path, provider_instance_id: str, authority: JsonObject, *, fresh: bool
) -> JsonObject:
    if not state_dir.is_absolute():
        raise ConfigError("Нужен абсолютный каталог разговоров")
    if not fresh:
        validate_existing_file(state_dir / "conversation.sqlite3")
    if not state_dir.exists() and fresh:
        state_dir.mkdir(parents=True, mode=0o700)
    with directory_lease(state_dir, create=True):
        return _prepare_directory_state(
            state_dir, provider_instance_id, authority, fresh=fresh
        )
