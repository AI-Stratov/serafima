"""Protected SQLite store for runtime CalDAV/IMAP settings and secret slot."""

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
    normalize_ca_file,
    request_fingerprint,
    resolve_connection_directory,
)

from serafima_mail_calendar.contracts import (
    DEFAULT_IMAP_FOLDER,
    DEFAULT_IMAP_PORT,
    DEFAULT_MEETING_LEAD_MINUTES,
    normalize_bool,
    normalize_caldav_url,
    normalize_imap_folder,
    normalize_imap_host,
    normalize_imap_port,
    normalize_important_senders,
    normalize_meeting_lead_minutes,
    normalize_optional_username,
    normalize_poll_interval,
    parse_secret_slot,
)

CONNECTION_DB_FILENAME = "mail_calendar_connection.sqlite3"
TOKEN_PREFIX = "m"
CREDENTIAL_INSTANCE_ID = "mail_calendar"
CREDENTIAL_ID = "mail_calendar.secret"

_SETTINGS_FIELDS = frozenset(
    {
        "caldav_enabled",
        "caldav_url",
        "caldav_username",
        "imap_enabled",
        "imap_host",
        "imap_port",
        "imap_use_ssl",
        "imap_username",
        "imap_folder",
        "important_senders",
        "meeting_lead_minutes",
        "poll_interval_seconds",
        "ca_file",
    }
)


def connection_directory(
    name: object, environ: Mapping[str, str] | None = None
) -> Path:
    return resolve_connection_directory(
        name, environ, label="подключения почты и календаря"
    )


def _bad_request(
    message: str = "Некорректные данные подключения почты и календаря",
) -> ServiceError:
    return ServiceError("bad_request", message, {})


@dataclass(frozen=True, slots=True)
class ManagedMailCalendarState:
    caldav_enabled: bool
    caldav_url: str | None
    caldav_username: str | None
    imap_enabled: bool
    imap_host: str | None
    imap_port: int
    imap_use_ssl: bool
    imap_username: str | None
    imap_folder: str
    important_senders: tuple[str, ...]
    meeting_lead_minutes: int
    poll_interval_seconds: int
    ca_file: str | None
    secret: str | None = field(repr=False)
    caldav_password: str | None = field(repr=False)
    imap_password: str | None = field(repr=False)
    token_revision: str = "m1"
    settings_revision: str = "s1"


class ManagedMailCalendarConnectionStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            CONNECTION_DB_FILENAME,
            token_prefix=TOKEN_PREFIX,
            unavailable_message="Хранилище подключения почты и календаря недоступно",
            bad_request_message="Некорректные данные подключения почты и календаря",
            invalid_token_message="Некорректный секрет почты и календаря",
            stale_token_message="Состояние секрета почты и календаря уже изменилось",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1),"
            " caldav_enabled INTEGER NOT NULL,"
            " caldav_url TEXT,"
            " caldav_username TEXT,"
            " imap_enabled INTEGER NOT NULL,"
            " imap_host TEXT,"
            " imap_port INTEGER NOT NULL,"
            " imap_use_ssl INTEGER NOT NULL,"
            " imap_username TEXT,"
            " imap_folder TEXT NOT NULL,"
            " important_senders_json TEXT NOT NULL,"
            " meeting_lead_minutes INTEGER NOT NULL,"
            " poll_interval_seconds INTEGER NOT NULL,"
            " ca_file TEXT,"
            " revision INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT OR IGNORE INTO settings VALUES "
            "(1, 1, NULL, NULL, 0, NULL, ?, 1, NULL, ?, '[]', ?, 0, NULL, 1)",
            (DEFAULT_IMAP_PORT, DEFAULT_IMAP_FOLDER, DEFAULT_MEETING_LEAD_MINUTES),
        )

    @staticmethod
    def _settings_row(
        connection: sqlite3.Connection,
    ) -> tuple[
        bool,
        str | None,
        str | None,
        bool,
        str | None,
        int,
        bool,
        str | None,
        str,
        tuple[str, ...],
        int,
        int,
        str | None,
        int,
    ]:
        row = connection.execute(
            "SELECT caldav_enabled, caldav_url, caldav_username,"
            " imap_enabled, imap_host, imap_port, imap_use_ssl,"
            " imap_username, imap_folder, important_senders_json,"
            " meeting_lead_minutes, poll_interval_seconds, ca_file, revision"
            " FROM settings WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or not isinstance(row[0], int)
            or (row[1] is not None and not isinstance(row[1], str))
            or (row[2] is not None and not isinstance(row[2], str))
            or not isinstance(row[3], int)
            or (row[4] is not None and not isinstance(row[4], str))
            or not isinstance(row[5], int)
            or not isinstance(row[6], int)
            or (row[7] is not None and not isinstance(row[7], str))
            or not isinstance(row[8], str)
            or not isinstance(row[9], str)
            or not isinstance(row[10], int)
            or not isinstance(row[11], int)
            or (row[12] is not None and not isinstance(row[12], str))
            or not isinstance(row[13], int)
            or row[13] < 1
        ):
            raise sqlite3.DatabaseError("invalid mail_calendar settings state")
        try:
            raw_senders = json.loads(row[9])
        except ValueError as exc:
            raise sqlite3.DatabaseError("invalid important_senders_json") from exc
        if not isinstance(raw_senders, list) or not all(
            isinstance(item, str) for item in raw_senders
        ):
            raise sqlite3.DatabaseError("invalid important_senders list")
        return (
            bool(row[0]),
            row[1],
            row[2],
            bool(row[3]),
            row[4],
            row[5],
            bool(row[6]),
            row[7],
            row[8],
            tuple(raw_senders),
            row[10],
            row[11],
            row[12],
            row[13],
        )

    def snapshot(self) -> ManagedMailCalendarState:
        with self._database() as connection:
            connection.execute("BEGIN")
            secret, token_rev = self._token_row(connection)
            (
                caldav_enabled,
                caldav_url,
                caldav_username,
                imap_enabled,
                imap_host,
                imap_port,
                imap_use_ssl,
                imap_username,
                imap_folder,
                important_senders,
                meeting_lead_minutes,
                poll_interval_seconds,
                ca_file,
                settings_rev,
            ) = self._settings_row(connection)
            caldav_pw, imap_pw = parse_secret_slot(secret)
            return ManagedMailCalendarState(
                caldav_enabled=caldav_enabled,
                caldav_url=caldav_url,
                caldav_username=caldav_username,
                imap_enabled=imap_enabled,
                imap_host=imap_host,
                imap_port=imap_port,
                imap_use_ssl=imap_use_ssl,
                imap_username=imap_username,
                imap_folder=imap_folder,
                important_senders=important_senders,
                meeting_lead_minutes=meeting_lead_minutes,
                poll_interval_seconds=poll_interval_seconds,
                ca_file=ca_file,
                secret=secret,
                caldav_password=caldav_pw,
                imap_password=imap_pw,
                token_revision=f"{TOKEN_PREFIX}{token_rev}",
                settings_revision=f"s{settings_rev}",
            )

    def public_status(self) -> JsonObject:
        state = self.snapshot()
        caldav_configured = bool(
            state.caldav_enabled
            and state.caldav_url
            and state.caldav_username
            and state.caldav_password
        )
        imap_configured = bool(
            state.imap_enabled
            and state.imap_host
            and state.imap_username
            and state.imap_password
        )
        return {
            "managed": True,
            "configured": caldav_configured or imap_configured,
            "caldav_configured": caldav_configured,
            "imap_configured": imap_configured,
            "token_configured": state.secret is not None,
            "caldav_password_configured": state.caldav_password is not None,
            "imap_password_configured": state.imap_password is not None,
            "caldav_enabled": state.caldav_enabled,
            "caldav_url": state.caldav_url,
            "caldav_username": state.caldav_username,
            "imap_enabled": state.imap_enabled,
            "imap_host": state.imap_host,
            "imap_port": state.imap_port,
            "imap_use_ssl": state.imap_use_ssl,
            "imap_username": state.imap_username,
            "imap_folder": state.imap_folder,
            "important_senders": list(state.important_senders),
            "meeting_lead_minutes": state.meeting_lead_minutes,
            "poll_interval_seconds": state.poll_interval_seconds,
            "ca_file": state.ca_file,
            "token_revision": state.token_revision,
            "settings_revision": state.settings_revision,
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict):
            raise _bad_request()
        allowed = {"request_id", "expected_resource_revision", *_SETTINGS_FIELDS}
        required = {"request_id", "expected_resource_revision"}
        if set(payload) - allowed or not required.issubset(payload):
            raise _bad_request()

        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(payload["expected_resource_revision"], "s")

        parsed_updates: dict[str, object] = {}
        if "caldav_enabled" in payload:
            parsed_updates["caldav_enabled"] = normalize_bool(
                payload["caldav_enabled"],
                label="caldav_enabled",
                on_error=_bad_request,
            )
        if "caldav_url" in payload:
            parsed_updates["caldav_url"] = normalize_caldav_url(
                payload["caldav_url"], on_error=_bad_request
            )
        if "caldav_username" in payload:
            parsed_updates["caldav_username"] = normalize_optional_username(
                payload["caldav_username"],
                label="caldav_username",
                on_error=_bad_request,
            )
        if "imap_enabled" in payload:
            parsed_updates["imap_enabled"] = normalize_bool(
                payload["imap_enabled"],
                label="imap_enabled",
                on_error=_bad_request,
            )
        if "imap_host" in payload:
            parsed_updates["imap_host"] = normalize_imap_host(
                payload["imap_host"], on_error=_bad_request
            )
        if "imap_port" in payload:
            parsed_updates["imap_port"] = normalize_imap_port(
                payload["imap_port"], on_error=_bad_request
            )
        if "imap_use_ssl" in payload:
            parsed_updates["imap_use_ssl"] = normalize_bool(
                payload["imap_use_ssl"],
                label="imap_use_ssl",
                on_error=_bad_request,
            )
        if "imap_username" in payload:
            parsed_updates["imap_username"] = normalize_optional_username(
                payload["imap_username"],
                label="imap_username",
                on_error=_bad_request,
            )
        if "imap_folder" in payload:
            parsed_updates["imap_folder"] = normalize_imap_folder(
                payload["imap_folder"], on_error=_bad_request
            )
        if "important_senders" in payload:
            parsed_updates["important_senders"] = list(
                normalize_important_senders(
                    payload["important_senders"], on_error=_bad_request
                )
            )
        if "meeting_lead_minutes" in payload:
            parsed_updates["meeting_lead_minutes"] = normalize_meeting_lead_minutes(
                payload["meeting_lead_minutes"], on_error=_bad_request
            )
        if "poll_interval_seconds" in payload:
            parsed_updates["poll_interval_seconds"] = normalize_poll_interval(
                payload["poll_interval_seconds"], on_error=_bad_request
            )
        if "ca_file" in payload:
            parsed_updates["ca_file"] = normalize_ca_file(
                payload["ca_file"], on_error=_bad_request
            )

        mark = request_fingerprint(
            "update_settings",
            cast(
                JsonObject,
                {
                    "expected_resource_revision": expected,
                    **parsed_updates,
                },
            ),
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "settings", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            (
                cur_caldav_enabled,
                cur_caldav_url,
                cur_caldav_username,
                cur_imap_enabled,
                cur_imap_host,
                cur_imap_port,
                cur_imap_use_ssl,
                cur_imap_username,
                cur_imap_folder,
                cur_important_senders,
                cur_meeting_lead,
                cur_poll_interval,
                cur_ca_file,
                cur_rev,
            ) = self._settings_row(connection)
            if expected != f"s{cur_rev}":
                raise ServiceError(
                    "stale_revision",
                    "Настройки почты и календаря уже изменились",
                    {"current_resource_revision": f"s{cur_rev}"},
                )

            new_caldav_enabled = cast(
                bool, parsed_updates.get("caldav_enabled", cur_caldav_enabled)
            )
            new_caldav_url = cast(
                str | None,
                (
                    parsed_updates["caldav_url"]
                    if "caldav_url" in parsed_updates
                    else cur_caldav_url
                ),
            )
            new_caldav_username = cast(
                str | None,
                (
                    parsed_updates["caldav_username"]
                    if "caldav_username" in parsed_updates
                    else cur_caldav_username
                ),
            )
            new_imap_enabled = cast(
                bool, parsed_updates.get("imap_enabled", cur_imap_enabled)
            )
            new_imap_host = cast(
                str | None,
                (
                    parsed_updates["imap_host"]
                    if "imap_host" in parsed_updates
                    else cur_imap_host
                ),
            )
            new_imap_port = cast(int, parsed_updates.get("imap_port", cur_imap_port))
            new_imap_use_ssl = cast(
                bool, parsed_updates.get("imap_use_ssl", cur_imap_use_ssl)
            )
            new_imap_username = cast(
                str | None,
                (
                    parsed_updates["imap_username"]
                    if "imap_username" in parsed_updates
                    else cur_imap_username
                ),
            )
            new_imap_folder = cast(
                str, parsed_updates.get("imap_folder", cur_imap_folder)
            )
            new_important_senders = (
                tuple(cast(list[str], parsed_updates["important_senders"]))
                if "important_senders" in parsed_updates
                else cur_important_senders
            )
            new_meeting_lead = cast(
                int, parsed_updates.get("meeting_lead_minutes", cur_meeting_lead)
            )
            new_poll_interval = cast(
                int, parsed_updates.get("poll_interval_seconds", cur_poll_interval)
            )
            new_ca_file = cast(
                str | None,
                (
                    parsed_updates["ca_file"]
                    if "ca_file" in parsed_updates
                    else cur_ca_file
                ),
            )

            before_tuple = (
                cur_caldav_enabled,
                cur_caldav_url,
                cur_caldav_username,
                cur_imap_enabled,
                cur_imap_host,
                cur_imap_port,
                cur_imap_use_ssl,
                cur_imap_username,
                cur_imap_folder,
                cur_important_senders,
                cur_meeting_lead,
                cur_poll_interval,
                cur_ca_file,
            )
            after_tuple = (
                new_caldav_enabled,
                new_caldav_url,
                new_caldav_username,
                new_imap_enabled,
                new_imap_host,
                new_imap_port,
                new_imap_use_ssl,
                new_imap_username,
                new_imap_folder,
                new_important_senders,
                new_meeting_lead,
                new_poll_interval,
                new_ca_file,
            )
            changed = after_tuple != before_tuple
            next_rev = cur_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE settings SET"
                    " caldav_enabled = ?, caldav_url = ?, caldav_username = ?,"
                    " imap_enabled = ?, imap_host = ?, imap_port = ?,"
                    " imap_use_ssl = ?, imap_username = ?, imap_folder = ?,"
                    " important_senders_json = ?, meeting_lead_minutes = ?,"
                    " poll_interval_seconds = ?, ca_file = ?, revision = ?"
                    " WHERE id = 1",
                    (
                        int(new_caldav_enabled),
                        new_caldav_url,
                        new_caldav_username,
                        int(new_imap_enabled),
                        new_imap_host,
                        new_imap_port,
                        int(new_imap_use_ssl),
                        new_imap_username,
                        new_imap_folder,
                        json.dumps(list(new_important_senders), ensure_ascii=False),
                        new_meeting_lead,
                        new_poll_interval,
                        new_ca_file,
                        next_rev,
                    ),
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "resource_revision": f"s{next_rev}",
                "changed": changed,
                "caldav_enabled": new_caldav_enabled,
                "caldav_url": new_caldav_url,
                "caldav_username": new_caldav_username,
                "imap_enabled": new_imap_enabled,
                "imap_host": new_imap_host,
                "imap_port": new_imap_port,
                "imap_use_ssl": new_imap_use_ssl,
                "imap_username": new_imap_username,
                "imap_folder": new_imap_folder,
                "important_senders": list(new_important_senders),
                "meeting_lead_minutes": new_meeting_lead,
                "poll_interval_seconds": new_poll_interval,
                "ca_file": new_ca_file,
            }
            self._remember(connection, "settings", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt
