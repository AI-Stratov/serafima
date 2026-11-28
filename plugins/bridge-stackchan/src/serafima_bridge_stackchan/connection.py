"""Protected SQLite store for runtime STT/TTS and Stackchan settings."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedTokenConnectionStore,
    normalize_http_url,
    request_fingerprint,
    resolve_connection_directory,
)


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(name, environ, label="настроек голоса")


def _bad_request(message: str = "Некорректные настройки голоса") -> ServiceError:
    return ServiceError("bad_request", message, {})


def _clean_short_str(raw: object, label: str, max_len: int) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise _bad_request(f"{label} должен быть строкой")
    cleaned = raw.strip()
    if len(cleaned) > max_len or any(ord(c) < 32 for c in cleaned):
        raise _bad_request(f"Некорректное значение {label}")
    return cleaned


@dataclass(frozen=True, slots=True)
class ManagedVoiceState:
    stt_url: str | None
    stt_token: str | None = field(repr=False)
    stt_model: str
    stt_language: str
    tts_url: str | None
    tts_model: str
    tts_voice: str
    ws_enabled: bool | None
    port: int | None
    persona_name: str
    token_revision: str
    settings_revision: str


class ManagedVoiceConnectionStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "voice_connection.sqlite3",
            token_prefix="v",
            unavailable_message="Хранилище настроек голоса недоступно",
            bad_request_message="Некорректные настройки голоса",
            invalid_token_message="Некорректный токен голосового сервиса",
            stale_token_message="Состояние токена голосового сервиса уже изменилось",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                stt_url TEXT,
                stt_model TEXT NOT NULL,
                stt_language TEXT NOT NULL,
                tts_url TEXT,
                tts_model TEXT NOT NULL,
                tts_voice TEXT NOT NULL,
                ws_enabled INTEGER NOT NULL,
                port INTEGER NOT NULL,
                persona_name TEXT NOT NULL,
                revision INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES"
            " (1, NULL, '', '', NULL, '', '', -1, -1, '', 1)"
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[str | None, str, str, str | None, str, str, int, int, str, int]:
        row = connection.execute(
            """
            SELECT stt_url, stt_model, stt_language, tts_url, tts_model, tts_voice,
                   ws_enabled, port, persona_name, revision
            FROM settings WHERE id = 1
            """
        ).fetchone()
        if (
            row is None
            or (row[0] is not None and not isinstance(row[0], str))
            or not isinstance(row[1], str)
            or not isinstance(row[2], str)
            or (row[3] is not None and not isinstance(row[3], str))
            or not isinstance(row[4], str)
            or not isinstance(row[5], str)
            or not isinstance(row[6], int)
            or not isinstance(row[7], int)
            or not isinstance(row[8], str)
            or not isinstance(row[9], int)
            or row[9] < 1
        ):
            raise sqlite3.DatabaseError("invalid voice settings state")
        return cast(
            tuple[str | None, str, str, str | None, str, str, int, int, str, int],
            tuple(row),
        )

    def snapshot(self) -> ManagedVoiceState:
        with self._database() as connection:
            connection.execute("BEGIN")
            token, token_rev = self._token_row(connection)
            (
                stt_url,
                stt_model,
                stt_language,
                tts_url,
                tts_model,
                tts_voice,
                ws_flag,
                port_val,
                persona_name,
                settings_rev,
            ) = self._settings_row(connection)
            return ManagedVoiceState(
                stt_url=stt_url,
                stt_token=token,
                stt_model=stt_model,
                stt_language=stt_language,
                tts_url=tts_url,
                tts_model=tts_model,
                tts_voice=tts_voice,
                ws_enabled=None if ws_flag < 0 else bool(ws_flag),
                port=None if port_val < 0 else port_val,
                persona_name=persona_name,
                token_revision=f"v{token_rev}",
                settings_revision=f"s{settings_rev}",
            )

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise _bad_request()
        allowed = {
            "request_id",
            "expected_resource_revision",
            "stt_url",
            "stt_model",
            "stt_language",
            "tts_url",
            "tts_model",
            "tts_voice",
            "ws_enabled",
            "port",
            "persona_name",
        }
        required = {"request_id", "expected_resource_revision", "stt_url", "ws_enabled"}
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")

        stt_url = normalize_http_url(
            payload.get("stt_url"), label="stt_url", on_error=_bad_request
        )
        stt_model = _clean_short_str(payload.get("stt_model", ""), "stt_model", 64)
        stt_language = _clean_short_str(
            payload.get("stt_language", ""), "stt_language", 16
        )
        tts_url = normalize_http_url(
            payload.get("tts_url"), label="tts_url", on_error=_bad_request
        )
        tts_model = _clean_short_str(payload.get("tts_model", ""), "tts_model", 64)
        tts_voice = _clean_short_str(payload.get("tts_voice", ""), "tts_voice", 64)
        persona_name = _clean_short_str(
            payload.get("persona_name", ""), "persona_name", 64
        )
        ws_enabled = payload.get("ws_enabled")
        if not isinstance(ws_enabled, bool):
            raise _bad_request("ws_enabled должен быть bool")

        has_explicit_port = "port" in payload and payload["port"] is not None
        if has_explicit_port:
            raw_port = payload["port"]
            if (
                isinstance(raw_port, bool)
                or not isinstance(raw_port, int)
                or (raw_port != 0 and not 1024 <= raw_port <= 65535)
            ):
                raise _bad_request("port должен быть 0 или 1024..65535")
            port_input: int | None = raw_port
        else:
            port_input = None

        mark = request_fingerprint(
            "update_settings",
            {
                "expected_resource_revision": expected,
                "stt_url": stt_url,
                "stt_model": stt_model,
                "stt_language": stt_language,
                "tts_url": tts_url,
                "tts_model": tts_model,
                "tts_voice": tts_voice,
                "ws_enabled": ws_enabled,
                "port": port_input,
                "persona_name": persona_name,
            },
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            (
                cur_stt_url,
                cur_stt_model,
                cur_stt_lang,
                cur_tts_url,
                cur_tts_model,
                cur_tts_voice,
                cur_ws,
                cur_port,
                cur_persona,
                cur_rev,
            ) = self._settings_row(connection)
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки голоса уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )
            ws_int = int(ws_enabled)
            next_port = port_input if port_input is not None else cur_port
            changed = (
                stt_url,
                stt_model,
                stt_language,
                tts_url,
                tts_model,
                tts_voice,
                ws_int,
                next_port,
                persona_name,
            ) != (
                cur_stt_url,
                cur_stt_model,
                cur_stt_lang,
                cur_tts_url,
                cur_tts_model,
                cur_tts_voice,
                cur_ws,
                cur_port,
                cur_persona,
            )
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    """
                    UPDATE settings
                    SET stt_url = ?, stt_model = ?, stt_language = ?,
                        tts_url = ?, tts_model = ?, tts_voice = ?,
                        ws_enabled = ?, port = ?, persona_name = ?, revision = ?
                    WHERE id = 1
                    """,
                    (
                        stt_url,
                        stt_model,
                        stt_language,
                        tts_url,
                        tts_model,
                        tts_voice,
                        ws_int,
                        next_port,
                        persona_name,
                        next_rev,
                    ),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "stt_url": stt_url,
                "stt_model": stt_model,
                "stt_language": stt_language,
                "tts_url": tts_url,
                "tts_model": tts_model,
                "tts_voice": tts_voice,
                "ws_enabled": ws_enabled,
                "port": 0 if next_port < 0 else next_port,
                "persona_name": persona_name,
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
