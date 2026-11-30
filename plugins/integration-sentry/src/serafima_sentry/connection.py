"""Protected SQLite store for runtime Sentry connection settings and token."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, JsonValue, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedTokenConnectionStore,
    normalize_ca_file,
    normalize_http_url,
    request_fingerprint,
    resolve_connection_directory,
)

from serafima_sentry.contracts import normalize_projects, normalize_slug


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="подключения Sentry")


def _bad_request(
    message: str = "Некорректные данные подключения Sentry",
) -> ServiceError:
    return ServiceError("bad_request", message, {})


@dataclass(frozen=True, slots=True)
class ManagedSentryState:
    base_url: str | None
    token: str | None = field(repr=False)
    ca_file: str | None
    organization: str
    projects: tuple[str, ...]
    poll_interval_seconds: int
    write_enabled: bool
    token_revision: str
    settings_revision: str


class ManagedSentryConnectionStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "sentry_connection.sqlite3",
            token_prefix="n",
            unavailable_message="Хранилище подключения Sentry недоступно",
            bad_request_message="Некорректные данные подключения Sentry",
            invalid_token_message="Некорректный токен Sentry",
            stale_token_message="Состояние токена Sentry уже изменилось",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, ca_file TEXT,"
            " organization TEXT NOT NULL, projects_json TEXT NOT NULL,"
            " poll_interval_seconds INTEGER NOT NULL,"
            " write_enabled INTEGER NOT NULL, revision INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES (1, NULL, NULL, '', '[]', 0, 0, 1)"
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[str | None, str | None, str, tuple[str, ...], int, bool, int]:
        row = connection.execute(
            "SELECT base_url, ca_file, organization, projects_json,"
            " poll_interval_seconds, write_enabled, revision"
            " FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or (row[0] is not None and not isinstance(row[0], str))
            or (row[1] is not None and not isinstance(row[1], str))
            or not isinstance(row[2], str)
            or not isinstance(row[3], str)
            or not isinstance(row[4], int)
            or row[5] not in (0, 1)
            or not isinstance(row[6], int)
            or row[6] < 1
        ):
            raise sqlite3.DatabaseError("invalid sentry settings state")
        parsed_projects = json.loads(row[3])
        if not isinstance(parsed_projects, list) or any(
            not isinstance(item, str) for item in parsed_projects
        ):
            raise sqlite3.DatabaseError("invalid sentry projects state")
        return (
            cast(str | None, row[0]),
            cast(str | None, row[1]),
            cast(str, row[2]),
            tuple(cast(list[str], parsed_projects)),
            cast(int, row[4]),
            bool(row[5]),
            cast(int, row[6]),
        )

    def snapshot(self) -> ManagedSentryState:
        with self._database() as connection:
            connection.execute("BEGIN")
            token, token_rev = self._token_row(connection)
            (
                base_url,
                ca_file,
                organization,
                projects,
                poll_interval,
                write_enabled,
                settings_rev,
            ) = self._settings_row(connection)
            return ManagedSentryState(
                base_url=base_url,
                token=token,
                ca_file=ca_file,
                organization=organization,
                projects=projects,
                poll_interval_seconds=poll_interval,
                write_enabled=write_enabled,
                token_revision=f"n{token_rev}",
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
            "organization": state.organization,
            "projects": list(state.projects),
            "poll_interval_seconds": state.poll_interval_seconds,
            "write_enabled": state.write_enabled,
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
            "organization",
            "projects",
            "poll_interval_seconds",
            "write_enabled",
            "ca_file",
        }
        required = {
            "request_id",
            "expected_resource_revision",
            "base_url",
            "organization",
        }
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")
        base_url = normalize_http_url(
            payload.get("base_url"), label="base_url Sentry", on_error=_bad_request
        )
        organization = normalize_slug(
            payload.get("organization"),
            label="organization",
            allow_empty=True,
            on_error=_bad_request,
        )
        projects = normalize_projects(
            payload.get("projects", []), label="projects", on_error=_bad_request
        )

        raw_interval = payload.get("poll_interval_seconds", 0)
        if (
            isinstance(raw_interval, bool)
            or not isinstance(raw_interval, int)
            or (raw_interval != 0 and not 60 <= raw_interval <= 3600)
        ):
            raise _bad_request("poll_interval_seconds должен быть 0 или 60..3600")

        raw_write_enabled = payload.get("write_enabled", False)
        if not isinstance(raw_write_enabled, bool):
            raise _bad_request("write_enabled должен быть булевым")

        ca_file = normalize_ca_file(payload.get("ca_file"), on_error=_bad_request)
        projects_list: list[JsonValue] = list(projects)
        mark = request_fingerprint(
            "update_settings",
            {
                "expected_resource_revision": expected,
                "base_url": base_url,
                "organization": organization,
                "projects": projects_list,
                "poll_interval_seconds": raw_interval,
                "write_enabled": raw_write_enabled,
                "ca_file": ca_file,
            },
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            (
                cur_url,
                cur_ca,
                cur_org,
                cur_projects,
                cur_interval,
                cur_write,
                cur_rev,
            ) = self._settings_row(connection)
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки Sentry уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )
            changed = (
                base_url,
                ca_file,
                organization,
                projects,
                raw_interval,
                raw_write_enabled,
            ) != (
                cur_url,
                cur_ca,
                cur_org,
                cur_projects,
                cur_interval,
                cur_write,
            )
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET base_url = ?, ca_file = ?, organization = ?,"
                    " projects_json = ?, poll_interval_seconds = ?,"
                    " write_enabled = ?, revision = ? WHERE id = 1",
                    (
                        base_url,
                        ca_file,
                        organization,
                        json.dumps(projects_list, ensure_ascii=False),
                        raw_interval,
                        int(raw_write_enabled),
                        next_rev,
                    ),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "base_url": base_url,
                "ca_file": ca_file,
                "organization": organization,
                "projects": projects_list,
                "poll_interval_seconds": raw_interval,
                "write_enabled": raw_write_enabled,
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
