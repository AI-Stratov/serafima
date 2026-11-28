"""Durable gateway projection of confirmed conversation grants."""

from __future__ import annotations

import fcntl
import os
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json, json_copy
from serafima_plugin_sdk import (
    directory_scope_sha256,
    directory_snapshot_ack,
    parse_directory_snapshot,
    validate_directory_generation,
    validate_directory_scope,
    sqlite_recovery_copy,
)

SCHEMA = (
    "CREATE TABLE authority(singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
    "authority_json TEXT NOT NULL)",
    "CREATE TABLE confirmed(singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
    "snapshot_json TEXT NOT NULL,snapshot_sha256 TEXT NOT NULL,quarantine TEXT)",
)


def validate_authority(value: JsonObject, instance_id: str) -> JsonObject:
    if set(value) != {
        "scope",
        "scope_sha256",
        "workspace_generation",
        "assistant_generation",
    }:
        raise ConfigError("Некорректная привязка каталога разговоров")
    scope = validate_directory_scope(value["scope"], "authority.scope")
    if (
        scope["reader_instance_id"] != instance_id
        or directory_scope_sha256(scope) != value["scope_sha256"]
    ):
        raise ConfigError("Каталог относится к другому подключению")
    for key in ("workspace_generation", "assistant_generation"):
        validate_directory_generation(value[key], "authority." + key)
    return json_copy(value)


def _ordinary(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ConfigError("Файл каталога не принадлежит подключению")


def _signature(connection: sqlite3.Connection) -> list:
    return [
        tuple(row)
        for row in connection.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]


def _check_schema(connection: sqlite3.Connection) -> None:
    with closing(sqlite3.connect(":memory:")) as reference:
        for statement in SCHEMA:
            reference.execute(statement)
        if tuple(connection.execute("PRAGMA user_version").fetchone()) != (
            1,
        ) or _signature(connection) != _signature(reference):
            raise ConfigError("Формат каталога разговоров не поддерживается")


class ConfirmedDirectoryStore:
    def __init__(
        self, state_dir: Path, instance_id: str, authority: JsonObject
    ) -> None:
        self.path = state_dir / "confirmed-directory.sqlite3"
        self.authority = validate_authority(authority, instance_id)
        self._connection: sqlite3.Connection | None = None
        self._lock: int | None = None

    def _owner(self, connection: sqlite3.Connection) -> None:
        _check_schema(connection)
        rows = connection.execute(
            "SELECT authority_json FROM authority WHERE singleton=1"
        ).fetchall()
        if [tuple(row) for row in rows] != [(canonical_json(self.authority),)]:
            raise ConfigError("Каталог относится к другому подключению")

    def open(self) -> None:
        if self._connection is not None:
            return
        for ancestor in (self.path.parent, *self.path.parent.parents):
            if ancestor.is_symlink() or (ancestor.exists() and not ancestor.is_dir()):
                raise ConfigError("Каталог разговоров недоступен")
        _ordinary(self.path)
        if not self.path.is_file():
            raise ConfigError("Не найден подтверждённый каталог разговоров")
        for suffix in ("-wal", "-shm"):
            if Path(str(self.path) + suffix).exists():
                raise ConfigError("Формат журнала каталога не поддерживается")
        for path in (self.path.with_suffix(".lock"), Path(str(self.path) + "-journal")):
            _ordinary(path)
        with self.path.open("rb") as stream:
            header = stream.read(20)
        if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
            raise ConfigError("Формат каталога не поддерживается")
        uri = self.path.absolute().as_uri()
        try:
            self._lock = os.open(
                self.path.with_suffix(".lock"),
                os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                0o600,
            )
            info = os.fstat(self._lock)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
            ):
                raise ConfigError("Не подтверждён владелец каталога")
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with sqlite_recovery_copy(self.path) as probe:
                self._owner(probe)
                if tuple(probe.execute("PRAGMA quick_check").fetchone()) != ("ok",):
                    raise ConfigError("Каталог разговоров повреждён")
                checker = ConfirmedDirectoryStore(
                    self.path.parent,
                    cast(
                        str,
                        cast(JsonObject, self.authority["scope"])["reader_instance_id"],
                    ),
                    self.authority,
                )
                checker._connection = probe
                checker.read()
            connection = sqlite3.connect(
                uri + "?mode=rw", uri=True, timeout=0, isolation_level=None
            )
            self._connection = connection
            connection.execute("PRAGMA synchronous=FULL")
            self._owner(connection)
            if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ConfigError("Каталог разговоров повреждён")
            self.read()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.close()
        owner, self._lock = self._lock, None
        if owner is not None:
            os.close(owner)

    def _require(self) -> sqlite3.Connection:
        if self._connection is None:
            raise ServiceError(
                "directory_unavailable", "Каталог разговоров недоступен", {}
            )
        return self._connection

    def read(self) -> JsonObject:
        row = (
            self._require()
            .execute(
                "SELECT snapshot_json,snapshot_sha256,quarantine FROM confirmed WHERE singleton=1"
            )
            .fetchone()
        )
        if row is None:
            raise ConfigError("Подтверждённый каталог отсутствует")
        if row[2] is not None:
            raise ConfigError("Подтверждение подключения требует восстановления")
        snapshot = {"snapshot_json": row[0], "snapshot_sha256": row[1]}
        body = parse_directory_snapshot(snapshot)
        if any(body[key] != value for key, value in self.authority.items()):
            raise ConfigError("Каталог относится к другому подключению")
        return snapshot

    def quarantine(self, code: str) -> None:
        if code not in {"directory_authority_mismatch", "stale_directory"}:
            raise ValueError("Некорректная причина остановки каталога")
        connection = self._require()
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "UPDATE confirmed SET quarantine=? WHERE singleton=1", (code,)
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def confirm(self, snapshot: JsonObject) -> JsonObject:
        body = parse_directory_snapshot(snapshot)
        if any(body[key] != value for key, value in self.authority.items()):
            raise ServiceError("directory_authority_mismatch", "Другое подключение", {})
        previous = self.read()
        old = parse_directory_snapshot(previous)
        before = cast(JsonObject, old["directory"])
        after = cast(JsonObject, body["directory"])
        before_rev = int(cast(str, before["resource_revision"])[2:])
        after_rev = int(cast(str, after["resource_revision"])[2:])
        if after_rev < before_rev:
            raise ServiceError("stale_directory", "Получен прежний каталог", {})
        if after_rev == before_rev:
            if snapshot != previous:
                raise ServiceError(
                    "directory_revision_conflict",
                    "Каталог изменился без новой версии",
                    {},
                )
            return directory_snapshot_ack(previous)
        known = {
            cast(JsonObject, row["conversation_ref"])["conversation_id"]
            for row in cast(list[JsonObject], before["conversations"])
        }
        offered = {
            cast(JsonObject, row["conversation_ref"])["conversation_id"]
            for row in cast(list[JsonObject], after["conversations"])
        }
        if not known <= offered:
            raise ServiceError(
                "directory_authority_mismatch",
                "Выданный разговор исчез из каталога",
                {},
            )
        connection = self._require()
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "UPDATE confirmed SET snapshot_json=?,snapshot_sha256=? WHERE singleton=1",
                (snapshot["snapshot_json"], snapshot["snapshot_sha256"]),
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        return directory_snapshot_ack(snapshot)


def preflight_directory_state(
    state_dir: Path, instance_id: str, authority: JsonObject, *, allow_absent: bool
) -> JsonObject:
    if not state_dir.is_absolute() or type(allow_absent) is not bool:
        raise ConfigError("Нужен явный режим проверки каталога разговоров")
    store = ConfirmedDirectoryStore(state_dir, instance_id, authority)
    for ancestor in (state_dir, *state_dir.parents):
        if ancestor.is_symlink() or (ancestor.exists() and not ancestor.is_dir()):
            raise ConfigError("Каталог разговоров недоступен")
    _ordinary(store.path)
    if not store.path.exists():
        if not allow_absent or any(
            path.exists() or path.is_symlink()
            for path in (
                store.path.with_suffix(".lock"),
                *(
                    Path(str(store.path) + suffix)
                    for suffix in ("-journal", "-wal", "-shm")
                ),
            )
        ):
            raise ConfigError("Не найден подтверждённый каталог разговоров")
        return {"exists": False}
    for suffix in ("-wal", "-shm"):
        if Path(str(store.path) + suffix).exists():
            raise ConfigError("Формат журнала каталога не поддерживается")
    _ordinary(Path(str(store.path) + "-journal"))
    with store.path.open("rb") as stream:
        header = stream.read(20)
    if header[:16] != b"SQLite format 3\x00" or header[18:20] != b"\x01\x01":
        raise ConfigError("Формат каталога не поддерживается")
    descriptor = os.open(
        store.path.with_suffix(".lock"),
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise ConfigError("Не подтверждён владелец каталога")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with sqlite_recovery_copy(store.path) as connection:
            store._owner(connection)
            if tuple(connection.execute("PRAGMA quick_check").fetchone()) != ("ok",):
                raise ConfigError("Каталог разговоров повреждён")
            store._connection = connection
            try:
                store.read()
            finally:
                store._connection = None
        return {"exists": True}
    finally:
        os.close(descriptor)


def prepare_directory_state(
    state_dir: Path,
    instance_id: str,
    authority: JsonObject,
    snapshot: JsonObject,
    *,
    allow_create: bool = True,
) -> JsonObject:
    if not state_dir.is_absolute() or type(allow_create) is not bool:
        raise ConfigError("Нужен явный режим подготовки каталога разговоров")
    authority = validate_authority(authority, instance_id)
    body = parse_directory_snapshot(snapshot)
    if any(body[key] != value for key, value in authority.items()):
        raise ConfigError("Каталог относится к другому подключению")
    store = ConfirmedDirectoryStore(state_dir, instance_id, authority)
    if store.path.exists() or store.path.is_symlink():
        store.open()
        try:
            return store.confirm(snapshot)
        finally:
            store.close()
    if not allow_create:
        raise ConfigError("Не найден подтверждённый каталог разговоров")
    for ancestor in (state_dir, *state_dir.parents):
        if ancestor.is_symlink() or (ancestor.exists() and not ancestor.is_dir()):
            raise ConfigError("Каталог разговоров недоступен")
    state_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if state_dir.is_symlink() or state_dir.stat().st_uid != os.getuid():
        raise ConfigError("Каталог состояния принадлежит другому владельцу")
    os.chmod(state_dir, 0o700)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".confirmed-directory-", dir=state_dir
    )
    temporary = Path(temporary_name)
    temporary_identity = os.fstat(descriptor)
    os.close(descriptor)
    try:
        with closing(sqlite3.connect(temporary, isolation_level=None)) as connection:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("BEGIN IMMEDIATE")
            try:
                for statement in SCHEMA:
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO authority(singleton,authority_json) VALUES(1,?)",
                    (canonical_json(authority),),
                )
                connection.execute(
                    "INSERT INTO confirmed(singleton,snapshot_json,snapshot_sha256) VALUES(1,?,?)",
                    (snapshot["snapshot_json"], snapshot["snapshot_sha256"]),
                )
                connection.execute("PRAGMA user_version=1")
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.link(temporary, store.path, follow_symlinks=False)
        descriptor = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        current = temporary.lstat()
        if (
            current.st_dev != temporary_identity.st_dev
            or current.st_ino != temporary_identity.st_ino
            or not stat.S_ISREG(current.st_mode)
        ):
            raise ConfigError("Временный файл каталога был заменён")
        temporary.unlink()
    return directory_snapshot_ack(snapshot)
