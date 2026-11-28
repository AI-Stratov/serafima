"""Managed SQLite connection and review-deadline store for serafima.integration.gitlab."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedUrlTokenConnectionStore,
    request_fingerprint,
    resolve_connection_directory,
)

DEADLINES = ("60", "300", "600")

__all__ = [
    "DEADLINES",
    "ManagedConnection",
    "ManagedConnectionStore",
    "connection_directory",
]


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="подключения GitLab")


@dataclass(frozen=True, slots=True)
class ManagedConnection:
    base_url: str
    token: str = field(repr=False)
    review_deadline_seconds: float
    resource_revision: str


class ManagedConnectionStore(ProtectedUrlTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "connection.sqlite3",
            revision_prefix="g",
            url_label="GitLab",
            unavailable_message="Хранилище подключения GitLab недоступно",
            bad_request_message="Некорректные данные подключения GitLab",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedUrlTokenConnectionStore._create_url_token_and_requests_tables(
            connection
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), deadline TEXT NOT NULL,"
            " revision INTEGER NOT NULL)"
        )
        connection.execute("INSERT OR IGNORE INTO settings VALUES (1, '300', 1)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings_history ("
            "revision INTEGER PRIMARY KEY, request_id TEXT NOT NULL,"
            " before_deadline TEXT NOT NULL, deadline TEXT NOT NULL,"
            " before_revision INTEGER NOT NULL)"
        )

    @staticmethod
    def _settings(connection: sqlite3.Connection) -> tuple[str, int]:
        row = connection.execute(
            "SELECT deadline, revision FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or row[0] not in DEADLINES
            or not isinstance(row[1], int)
            or row[1] < 1
        ):
            raise sqlite3.DatabaseError("invalid settings state")
        return cast(tuple[str, int], tuple(row))

    def snapshot(self) -> ManagedConnection | None:
        with self._database() as connection:
            connection.execute("BEGIN")
            base_url, token, generation = self._connection(connection)
            deadline, _ = self._settings(connection)
            if base_url is None or token is None:
                return None
            return ManagedConnection(base_url, token, float(deadline), f"g{generation}")

    @contextmanager
    def fence(self, expected_resource_revision: str) -> Iterator[None]:
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _, token, generation = self._connection(connection)
            if token is None or expected_resource_revision != f"g{generation}":
                raise ServiceError(
                    "connection_changed", "Подключение GitLab изменилось", {}
                )
            yield
            connection.execute("COMMIT")

    def settings(self) -> JsonObject:
        with self._database() as connection:
            deadline, revision = self._settings(connection)
            return {
                "review_deadline_seconds": deadline,
                "resource_revision": f"s{revision}",
            }

    def set_review_deadline(self, payload: JsonObject) -> JsonObject:
        value = self._exact(
            payload,
            {"request_id", "expected_resource_revision", "review_deadline_seconds"},
        )
        request_id = self._validate_request_id(value["request_id"])
        expected = self._validate_revision(value["expected_resource_revision"], "s")
        deadline = value["review_deadline_seconds"]
        if not isinstance(deadline, str) or deadline not in DEADLINES:
            raise self._bad_request()
        mark = request_fingerprint("set_review_deadline", value)
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            before_deadline, before_revision = self._settings(connection)
            if expected != f"s{before_revision}":
                raise ServiceError(
                    "stale_revision",
                    "Настройка уже изменилась",
                    {"current_resource_revision": f"s{before_revision}"},
                )
            changed = deadline != before_deadline
            revision = before_revision + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET deadline = ?, revision = ? WHERE id = 1",
                    (deadline, revision),
                )
                connection.execute(
                    "INSERT INTO settings_history VALUES (?, ?, ?, ?, ?)",
                    (revision, request_id, before_deadline, deadline, before_revision),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "command_id": "set_review_deadline",
                "input": {"review_deadline_seconds": deadline},
                "before_revision": f"s{before_revision}",
                "resource_revision": f"s{revision}",
                "changed": changed,
                "result": {"review_deadline_seconds": deadline},
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt

    def settings_request(self, request_id: object) -> JsonObject:
        return self._request_status("settings", request_id)

    def settings_history(self, limit: object) -> JsonObject:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise self._bad_request()
        with self._database() as connection:
            rows = connection.execute(
                "SELECT request_id, before_deadline, deadline, before_revision,"
                " revision FROM settings_history ORDER BY revision DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return {
                "changes": [
                    {
                        "request_id": row[0],
                        "before_review_deadline_seconds": row[1],
                        "review_deadline_seconds": row[2],
                        "before_revision": f"s{row[3]}",
                        "resource_revision": f"s{row[4]}",
                    }
                    for row in rows
                ]
            }
