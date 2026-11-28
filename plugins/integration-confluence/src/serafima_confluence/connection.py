"""Protected SQLite store for runtime Confluence connection settings and token."""

from __future__ import annotations

import re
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

_SPACE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="подключения Confluence")


def _bad_request(
    message: str = "Некорректные данные подключения Confluence",
) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _normalize_space(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _bad_request("default_space должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if _SPACE_RE.fullmatch(cleaned) is None:
        raise _bad_request("Некорректное имя пространства Confluence")
    return cleaned


@dataclass(frozen=True, slots=True)
class ManagedConfluenceState:
    base_url: str | None
    token: str | None = field(repr=False)
    ca_file: str | None
    default_space: str | None
    token_revision: str
    settings_revision: str


class ManagedConfluenceConnectionStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "confluence_connection.sqlite3",
            token_prefix="c",
            unavailable_message="Хранилище подключения Confluence недоступно",
            bad_request_message="Некорректные данные подключения Confluence",
            invalid_token_message="Некорректный токен Confluence",
            stale_token_message="Состояние токена Confluence уже изменилось",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, ca_file TEXT,"
            " default_space TEXT, revision INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES (1, NULL, NULL, NULL, 1)"
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[str | None, str | None, str | None, int]:
        row = connection.execute(
            "SELECT base_url, ca_file, default_space, revision FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or (row[0] is not None and not isinstance(row[0], str))
            or (row[1] is not None and not isinstance(row[1], str))
            or (row[2] is not None and not isinstance(row[2], str))
            or not isinstance(row[3], int)
            or row[3] < 1
        ):
            raise sqlite3.DatabaseError("invalid confluence settings state")
        return cast(tuple[str | None, str | None, str | None, int], tuple(row))

    def snapshot(self) -> ManagedConfluenceState:
        with self._database() as connection:
            connection.execute("BEGIN")
            token, token_rev = self._token_row(connection)
            base_url, ca_file, default_space, settings_rev = self._settings_row(
                connection
            )
            return ManagedConfluenceState(
                base_url=base_url,
                token=token,
                ca_file=ca_file,
                default_space=default_space,
                token_revision=f"c{token_rev}",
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
            "default_space": state.default_space,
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
            "default_space",
            "ca_file",
        }
        required = {"request_id", "expected_resource_revision", "base_url"}
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")
        base_url = normalize_http_url(
            payload.get("base_url"), label="base_url Confluence", on_error=_bad_request
        )
        default_space = _normalize_space(payload.get("default_space"))
        ca_file = normalize_ca_file(payload.get("ca_file"), on_error=_bad_request)
        mark = request_fingerprint(
            "update_settings",
            {
                "expected_resource_revision": expected,
                "base_url": base_url,
                "default_space": default_space,
                "ca_file": ca_file,
            },
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            cur_url, cur_ca, cur_space, cur_rev = self._settings_row(connection)
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки Confluence уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )
            changed = (base_url, ca_file, default_space) != (
                cur_url,
                cur_ca,
                cur_space,
            )
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET base_url = ?, ca_file = ?, default_space = ?,"
                    " revision = ? WHERE id = 1",
                    (base_url, ca_file, default_space, next_rev),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "base_url": base_url,
                "ca_file": ca_file,
                "default_space": default_space,
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
