"""Protected SQLite store for runtime Telegram connection settings and session secret."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedTokenConnectionStore,
    request_fingerprint,
    resolve_connection_directory,
)

from serafima_telegram.contracts import (
    CONNECTION_DB_NAME,
    CREDENTIAL_ID,
    CREDENTIAL_INSTANCE_ID,
    DEDICATED_SESSION_WARNING,
    DEFAULT_SESSION_NAME,
    TOKEN_PREFIX,
    AllowedChat,
    SessionBackendName,
    normalize_api_id,
    normalize_backend_dsn,
    normalize_mention_handles,
    normalize_poll_interval,
    normalize_session_backend,
    normalize_session_name,
    parse_allowed_chats,
    parse_session_secret,
)


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="подключения Telegram")


def _bad_request(
    message: str = "Некорректные данные подключения Telegram",
) -> ServiceError:
    return ServiceError("bad_request", message, {})


@dataclass(frozen=True, slots=True)
class ManagedTelegramState:
    api_id: int | None
    secret_payload: str | None = field(repr=False)
    session_backend: SessionBackendName
    session_name: str
    backend_dsn: str | None = field(repr=False)
    poll_interval_seconds: int
    mention_handles: tuple[str, ...]
    allowed_chats: tuple[AllowedChat, ...]
    token_revision: str
    settings_revision: str


class ManagedTelegramConnectionStore(ProtectedTokenConnectionStore):
    db_name = CONNECTION_DB_NAME
    token_prefix = TOKEN_PREFIX
    instance_id = CREDENTIAL_INSTANCE_ID
    credential_id = CREDENTIAL_ID

    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            CONNECTION_DB_NAME,
            token_prefix=TOKEN_PREFIX,
            unavailable_message="Хранилище подключения Telegram недоступно",
            bad_request_message="Некорректные данные подключения Telegram",
            invalid_token_message="Некорректный секрет сессии Telegram",
            stale_token_message="Состояние сессии Telegram уже изменилось",
        )

    @property
    def directory(self) -> Path:
        return self._directory

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1),"
            " api_id INTEGER,"
            " session_backend TEXT NOT NULL,"
            " session_name TEXT NOT NULL,"
            " backend_dsn TEXT,"
            " poll_interval_seconds INTEGER NOT NULL,"
            " mention_handles_json TEXT NOT NULL,"
            " allowed_chats_json TEXT NOT NULL,"
            " revision INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES (1, NULL, ?, ?, NULL, 0, '[]', '[]', 1)",
            ("sqlite", DEFAULT_SESSION_NAME),
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[
        int | None,
        SessionBackendName,
        str,
        str | None,
        int,
        tuple[str, ...],
        tuple[AllowedChat, ...],
        int,
    ]:
        row = connection.execute(
            "SELECT api_id, session_backend, session_name, backend_dsn,"
            " poll_interval_seconds, mention_handles_json, allowed_chats_json, revision"
            " FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or (
                row[0] is not None
                and (isinstance(row[0], bool) or not isinstance(row[0], int))
            )
            or not isinstance(row[1], str)
            or not isinstance(row[2], str)
            or (row[3] is not None and not isinstance(row[3], str))
            or isinstance(row[4], bool)
            or not isinstance(row[4], int)
            or not isinstance(row[5], str)
            or not isinstance(row[6], str)
            or isinstance(row[7], bool)
            or not isinstance(row[7], int)
            or row[7] < 1
        ):
            raise sqlite3.DatabaseError("invalid telegram settings state")
        try:
            backend = normalize_session_backend(row[1], on_error=sqlite3.DatabaseError)
            session_name = normalize_session_name(
                row[2], on_error=sqlite3.DatabaseError
            )
            mention_handles = normalize_mention_handles(
                json.loads(row[5]), on_error=sqlite3.DatabaseError
            )
            allowed_chats = parse_allowed_chats(
                json.loads(row[6]), on_error=sqlite3.DatabaseError
            )
        except (ValueError, TypeError) as exc:
            raise sqlite3.DatabaseError("corrupted telegram settings json") from exc
        return (
            cast(int | None, row[0]),
            backend,
            session_name,
            cast(str | None, row[3]),
            cast(int, row[4]),
            mention_handles,
            allowed_chats,
            cast(int, row[7]),
        )

    def snapshot(self) -> ManagedTelegramState:
        with self._database() as connection:
            connection.execute("BEGIN")
            secret_payload, token_rev = self._token_row(connection)
            (
                api_id,
                session_backend,
                session_name,
                backend_dsn,
                poll_interval,
                mention_handles,
                allowed_chats,
                settings_rev,
            ) = self._settings_row(connection)
            return ManagedTelegramState(
                api_id=api_id,
                secret_payload=secret_payload,
                session_backend=session_backend,
                session_name=session_name,
                backend_dsn=backend_dsn,
                poll_interval_seconds=poll_interval,
                mention_handles=mention_handles,
                allowed_chats=allowed_chats,
                token_revision=f"{TOKEN_PREFIX}{token_rev}",
                settings_revision=f"s{settings_rev}",
            )

    def public_status(self, *, fallback_api_hash: str | None = None) -> JsonObject:
        state = self.snapshot()
        creds = parse_session_secret(
            state.secret_payload, fallback_api_hash=fallback_api_hash
        )
        session_ready = (
            bool(creds.session_string)
            if state.session_backend == "sqlite"
            else bool(state.backend_dsn)
        )
        configured = bool(state.api_id and creds.api_hash and session_ready)
        return {
            "managed": True,
            "read_only": True,
            "configured": configured,
            "token_configured": state.secret_payload is not None,
            "api_hash_configured": creds.api_hash is not None,
            "session_configured": session_ready,
            "api_id": state.api_id,
            "session_backend": state.session_backend,
            "session_name": state.session_name,
            "backend_dsn_configured": state.backend_dsn is not None,
            "poll_interval_seconds": state.poll_interval_seconds,
            "mention_handles": list(state.mention_handles),
            "allowed_chats": [chat.to_json() for chat in state.allowed_chats],
            "token_revision": state.token_revision,
            "settings_revision": state.settings_revision,
            "credential_instance_id": CREDENTIAL_INSTANCE_ID,
            "credential_id": CREDENTIAL_ID,
            "session_warning": DEDICATED_SESSION_WARNING,
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise _bad_request()
        allowed = {
            "request_id",
            "expected_resource_revision",
            "api_id",
            "session_backend",
            "session_name",
            "backend_dsn",
            "poll_interval_seconds",
            "mention_handles",
            "allowed_chats",
        }
        required = {"request_id", "expected_resource_revision"}
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")

        has_api_id = "api_id" in payload
        new_api_id = (
            normalize_api_id(payload.get("api_id"), on_error=_bad_request)
            if has_api_id
            else None
        )
        has_backend = "session_backend" in payload
        new_backend = (
            normalize_session_backend(
                payload.get("session_backend"), on_error=_bad_request
            )
            if has_backend
            else None
        )
        has_session_name = "session_name" in payload
        new_session_name = (
            normalize_session_name(payload.get("session_name"), on_error=_bad_request)
            if has_session_name
            else None
        )
        has_dsn = "backend_dsn" in payload
        new_dsn = (
            normalize_backend_dsn(payload.get("backend_dsn"), on_error=_bad_request)
            if has_dsn
            else None
        )
        has_interval = "poll_interval_seconds" in payload
        new_interval = (
            normalize_poll_interval(
                payload.get("poll_interval_seconds"), on_error=_bad_request
            )
            if has_interval
            else None
        )
        has_mentions = "mention_handles" in payload
        new_mentions = (
            normalize_mention_handles(
                payload.get("mention_handles"), on_error=_bad_request
            )
            if has_mentions
            else None
        )
        has_chats = "allowed_chats" in payload
        new_chats = (
            parse_allowed_chats(payload.get("allowed_chats"), on_error=_bad_request)
            if has_chats
            else None
        )

        fp_body: JsonObject = {"expected_resource_revision": expected}
        if has_api_id:
            fp_body["api_id"] = new_api_id
        if has_backend:
            fp_body["session_backend"] = new_backend
        if has_session_name:
            fp_body["session_name"] = new_session_name
        if has_dsn:
            fp_body["backend_dsn"] = new_dsn
        if has_interval:
            fp_body["poll_interval_seconds"] = new_interval
        if has_mentions and new_mentions is not None:
            fp_body["mention_handles"] = list(new_mentions)
        if has_chats and new_chats is not None:
            fp_body["allowed_chats"] = [chat.to_json() for chat in new_chats]
        mark = request_fingerprint("update_settings", fp_body)

        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            (
                cur_api_id,
                cur_backend,
                cur_session_name,
                cur_dsn,
                cur_interval,
                cur_mentions,
                cur_chats,
                cur_rev,
            ) = self._settings_row(connection)
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки Telegram уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )

            final_api_id = new_api_id if has_api_id else cur_api_id
            final_backend = (
                new_backend
                if (has_backend and new_backend is not None)
                else cur_backend
            )
            final_session_name = (
                new_session_name
                if (has_session_name and new_session_name is not None)
                else cur_session_name
            )
            final_dsn = new_dsn if has_dsn else cur_dsn
            final_interval = (
                new_interval
                if (has_interval and new_interval is not None)
                else cur_interval
            )
            final_mentions = (
                new_mentions
                if (has_mentions and new_mentions is not None)
                else cur_mentions
            )
            final_chats = (
                new_chats if (has_chats and new_chats is not None) else cur_chats
            )

            changed = (
                final_api_id,
                final_backend,
                final_session_name,
                final_dsn,
                final_interval,
                final_mentions,
                final_chats,
            ) != (
                cur_api_id,
                cur_backend,
                cur_session_name,
                cur_dsn,
                cur_interval,
                cur_mentions,
                cur_chats,
            )
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET api_id = ?, session_backend = ?,"
                    " session_name = ?, backend_dsn = ?, poll_interval_seconds = ?,"
                    " mention_handles_json = ?, allowed_chats_json = ?, revision = ?"
                    " WHERE id = 1",
                    (
                        final_api_id,
                        final_backend,
                        final_session_name,
                        final_dsn,
                        final_interval,
                        json.dumps(list(final_mentions), ensure_ascii=False),
                        json.dumps(
                            [chat.to_json() for chat in final_chats],
                            ensure_ascii=False,
                        ),
                        next_rev,
                    ),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "api_id": final_api_id,
                "session_backend": final_backend,
                "session_name": final_session_name,
                "backend_dsn_configured": final_dsn is not None,
                "poll_interval_seconds": final_interval,
                "mention_handles": list(final_mentions),
                "allowed_chats": [chat.to_json() for chat in final_chats],
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
