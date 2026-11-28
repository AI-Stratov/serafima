"""Protected SQLite store for runtime Jira connection settings and token."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedTokenConnectionStore,
    normalize_ca_file,
    normalize_http_url,
    request_fingerprint,
    resolve_connection_directory,
)


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="подключения Jira")


def _bad_request(message: str = "Некорректные данные подключения Jira") -> ServiceError:
    return ServiceError("bad_request", message, {})


@dataclass(frozen=True, slots=True)
class ManagedJiraState:
    base_url: str | None
    token: str | None = field(repr=False)
    ca_file: str | None
    poll_jql: str
    poll_interval_seconds: int
    token_revision: str
    settings_revision: str


class ManagedJiraConnectionStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "jira_connection.sqlite3",
            token_prefix="j",
            unavailable_message="Хранилище подключения Jira недоступно",
            bad_request_message="Некорректные данные подключения Jira",
            invalid_token_message="Некорректный токен Jira",
            stale_token_message="Состояние токена Jira уже изменилось",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, ca_file TEXT,"
            " poll_jql TEXT NOT NULL, poll_interval_seconds INTEGER NOT NULL,"
            " revision INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES (1, NULL, NULL, '', 0, 1)"
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[str | None, str | None, str, int, int]:
        row = connection.execute(
            "SELECT base_url, ca_file, poll_jql, poll_interval_seconds, revision"
            " FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or (row[0] is not None and not isinstance(row[0], str))
            or (row[1] is not None and not isinstance(row[1], str))
            or not isinstance(row[2], str)
            or not isinstance(row[3], int)
            or not isinstance(row[4], int)
            or row[4] < 1
        ):
            raise sqlite3.DatabaseError("invalid jira settings state")
        return cast(tuple[str | None, str | None, str, int, int], tuple(row))

    def snapshot(self) -> ManagedJiraState:
        with self._database() as connection:
            connection.execute("BEGIN")
            token, token_rev = self._token_row(connection)
            base_url, ca_file, poll_jql, poll_interval, settings_rev = (
                self._settings_row(connection)
            )
            return ManagedJiraState(
                base_url=base_url,
                token=token,
                ca_file=ca_file,
                poll_jql=poll_jql,
                poll_interval_seconds=poll_interval,
                token_revision=f"j{token_rev}",
                settings_revision=f"s{settings_rev}",
            )

    def public_status(self) -> JsonObject:
        state = self.snapshot()
        return {
            "managed": True,
            "configured": bool(state.base_url and state.token),
            "token_configured": state.token is not None,
            "base_url": state.base_url,
            "ca_file": state.ca_file,
            "poll_jql": state.poll_jql,
            "poll_interval_seconds": state.poll_interval_seconds,
            "token_revision": state.token_revision,
            "settings_revision": state.settings_revision,
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise _bad_request()
        allowed = {
            "request_id",
            "expected_resource_revision",
            "base_url",
            "poll_jql",
            "poll_interval_seconds",
            "ca_file",
        }
        required = {"request_id", "expected_resource_revision", "base_url", "poll_jql"}
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")
        base_url = normalize_http_url(
            payload.get("base_url"), label="base_url Jira", on_error=_bad_request
        )
        raw_jql = payload.get("poll_jql")
        if not isinstance(raw_jql, str) or len(raw_jql) > 2000:
            raise _bad_request("poll_jql должен быть строкой до 2000 символов")
        poll_jql = raw_jql.strip()

        raw_interval = payload.get("poll_interval_seconds", 0)
        if (
            isinstance(raw_interval, bool)
            or not isinstance(raw_interval, int)
            or (raw_interval != 0 and not 60 <= raw_interval <= 3600)
        ):
            raise _bad_request("poll_interval_seconds должен быть 0 или 60..3600")

        ca_file = normalize_ca_file(payload.get("ca_file"), on_error=_bad_request)
        mark = request_fingerprint(
            "update_settings",
            {
                "expected_resource_revision": expected,
                "base_url": base_url,
                "poll_jql": poll_jql,
                "poll_interval_seconds": raw_interval,
                "ca_file": ca_file,
            },
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            cur_url, cur_ca, cur_jql, cur_interval, cur_rev = self._settings_row(
                connection
            )
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки Jira уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )
            changed = (base_url, ca_file, poll_jql, raw_interval) != (
                cur_url,
                cur_ca,
                cur_jql,
                cur_interval,
            )
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET base_url = ?, ca_file = ?, poll_jql = ?,"
                    " poll_interval_seconds = ?, revision = ? WHERE id = 1",
                    (base_url, ca_file, poll_jql, raw_interval, next_rev),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "base_url": base_url,
                "ca_file": ca_file,
                "poll_jql": poll_jql,
                "poll_interval_seconds": raw_interval,
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
