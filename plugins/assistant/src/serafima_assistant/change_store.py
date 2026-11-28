"""Owned schema6 change receipts share the existing Assistant turn and reply writer."""

from __future__ import annotations

import json
import hashlib
import sqlite3
import uuid
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import sqlite_recovery_copy
from serafima_plugin_sdk.contracts import change_execution as e
from serafima_plugin_sdk.contracts import change_ingress as i
from serafima_plugin_sdk.contracts import change_outcome as o

from .change_events import SOURCE_MAX_BYTES, checked_source, presentation
from .change_schema import CHANGE_TABLES, TURN_TABLE
from .directory import check_authority, validate_existing_file
from .failure_text import failure_output
from .schema import SCHEMA_V4, check_schema
from .store import (
    ConversationStore,
    SCTurnRow,
    StoreError,
    _immediate_transaction,
    _new_sc_body,
    _turn_row,
    _TURN_FIELDS,
    _TURN_FROM,
    sc_reply_id,
)


def owned_object(raw: str, sha256: str, maximum: int) -> JsonObject:
    if (
        len(raw.encode()) > maximum
        or hashlib.sha256(raw.encode()).hexdigest() != sha256
    ):
        raise StoreError("Не совпадает хеш сохранённого инженерного источника")
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or canonical_json(value) != raw:
            raise ValueError("noncanonical object")
        return value
    except (ValueError, TypeError) as error:
        raise StoreError("Сохранённый инженерный источник повреждён") from error


def _change_identity(
    provider_instance_id: str,
    authority: JsonObject,
    work_provider: str,
    workspace_provider: str,
) -> JsonObject:
    authority = i.validate_change_authority(authority)
    scope = cast(JsonObject, authority["scope"])
    if (
        scope["issuer_instance_id"] != workspace_provider
        or scope["assistant_provider_instance_id"] != provider_instance_id
        or not isinstance(work_provider, str)
        or not 1 <= len(work_provider) <= 128
    ):
        raise ConfigError("Инженерные исходы относятся к другому подключению")
    return {
        "work": work_provider,
        "workspace": workspace_provider,
        "authority": deepcopy(authority),
    }


class ChangeConversationStore(ConversationStore):
    _turn_fields = (
        _TURN_FIELDS
        + ", ce.source_json AS change_source_json, ce.source_sha256 AS change_source_sha256"
    )
    _turn_from = (
        _TURN_FROM + " LEFT JOIN change_events ce ON ce.event_id=t.change_event_id"
    )
    _basis_kinds = (*ConversationStore._basis_kinds, "change_outcome")

    def __init__(
        self,
        state_dir: Path,
        provider_instance_id: str,
        *,
        authority: JsonObject,
        work_provider: str,
        workspace_provider: str,
        recover: bool = True,
    ) -> None:
        self.change_identity = _change_identity(
            provider_instance_id, authority, work_provider, workspace_provider
        )
        authority = cast(JsonObject, self.change_identity["authority"])
        narrow = {
            name: authority[name]
            for name in ("scope", "scope_sha256", "assistant_generation")
        }
        super().__init__(
            state_dir, provider_instance_id, directory_authority=narrow, recover=recover
        )

    def _check_binding(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT identity_json,identity_sha256 FROM change_binding WHERE singleton=1"
        ).fetchall()
        raw = canonical_json(self.change_identity)
        if [tuple(row) for row in rows] != [
            (raw, e.change_sha256(self.change_identity))
        ]:
            raise ConfigError("Инженерные исходы принадлежат другому подключению")

    def _preflight_directory(self, state_dir: Path) -> None:
        path = state_dir / "conversation.sqlite3"
        validate_existing_file(path)
        with sqlite_recovery_copy(path) as connection:
            connection.row_factory = sqlite3.Row
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (5, 6):
                raise StoreError("Требуется подготовить хранилище разговоров")
            probe = ChangeConversationStore.__new__(ChangeConversationStore)
            probe.__dict__.update(self.__dict__)
            probe._conn = connection
            check_authority(connection, cast(JsonObject, self.directory_authority))
            probe._validate(version)

    def _init_schema(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 5:
            self._validate(5)
            self._conn.execute("PRAGMA foreign_keys=OFF")
            try:
                with _immediate_transaction(self._conn) as connection:
                    check_schema(connection, 5)
                    check_authority(
                        connection, cast(JsonObject, self.directory_authority)
                    )
                    for statement in CHANGE_TABLES:
                        connection.execute(statement)
                    connection.execute(
                        "INSERT INTO change_binding VALUES (1,?,?)",
                        (
                            canonical_json(self.change_identity),
                            e.change_sha256(self.change_identity),
                        ),
                    )
                    connection.execute(
                        TURN_TABLE.replace(
                            "CREATE TABLE turns (", "CREATE TABLE new_turns (", 1
                        )
                    )
                    columns = ",".join(
                        row[1] for row in connection.execute("PRAGMA table_info(turns)")
                    )
                    connection.execute(
                        f"INSERT INTO new_turns ({columns}) SELECT {columns} FROM turns"
                    )
                    connection.execute("DROP TABLE turns")
                    connection.execute("ALTER TABLE new_turns RENAME TO turns")
                    for statement in SCHEMA_V4[4:]:
                        connection.execute(statement)
                    connection.execute("PRAGMA user_version=6")
                    self._validate(6)
            finally:
                self._conn.execute("PRAGMA foreign_keys=ON")
        elif version != 6:
            raise StoreError("Профиль не поддерживает эту версию разговоров")
        self._check_binding(self._conn)

    def _validate(self, version: int | None = None) -> None:
        version = (
            self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version is None
            else version
        )
        super()._validate(version)
        if version in (6, 7):
            self._check_binding(self._conn)
            events = {
                row[0]
                for row in self._conn.execute("SELECT event_id FROM change_events")
            }
            turns = {
                row[0]
                for row in self._conn.execute(
                    "SELECT change_event_id FROM turns WHERE source_kind='change_outcome'"
                )
            }
            if events != turns:
                raise StoreError("Инженерные события и ходы должны сохраняться вместе")

    def get_change_event(self, event_id: str) -> JsonObject | None:
        row = self._conn.execute(
            "SELECT * FROM change_events WHERE event_id=?", (event_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            event = o.validate_assistant_change_event(
                owned_object(
                    row["request_json"], row["request_sha256"], i.INGRESS_MAX_BYTES
                )
            )
            receipt = o.validate_assistant_change_receipt(
                json.loads(row["receipt_json"])
            )
            source = owned_object(
                row["source_json"], row["source_sha256"], SOURCE_MAX_BYTES
            )
            if (
                canonical_json(event) != row["request_json"]
                or canonical_json(receipt) != row["receipt_json"]
                or canonical_json(source) != row["source_json"]
                or event["event_id"] != event_id
                or receipt["event_sha256"] != row["request_sha256"]
                or any(
                    receipt[name] != event[name]
                    for name in (
                        "event_id",
                        "conversation_ref",
                        "outcome_ref",
                        "route_ref",
                    )
                )
                or cast(JsonObject, event["conversation_ref"])["provider_instance_id"]
                != self.provider_instance_id
            ):
                raise ConfigError("Сохранённое событие не соответствует receipt")
            checked_source(event, source, self.change_identity)
        except (ConfigError, ValueError, TypeError, KeyError) as error:
            raise StoreError("Сохранённый инженерный исход повреждён") from error
        return {
            "event": event,
            "request_sha256": row["request_sha256"],
            "receipt": receipt,
            "source": source,
        }

    def _row(self, row: sqlite3.Row) -> SCTurnRow:
        value = _turn_row(row)
        if value.source_kind != "change_outcome":
            return value
        if row["change_source_json"] is None:
            raise StoreError("Ход не имеет сохранённого инженерного источника")
        try:
            event = presentation(
                value.request,
                owned_object(
                    row["change_source_json"],
                    row["change_source_sha256"],
                    SOURCE_MAX_BYTES,
                ),
                self.change_identity,
            )
        except (ConfigError, ValueError, KeyError, TypeError) as error:
            raise StoreError("Инженерный источник хода повреждён") from error
        return replace(value, event=event, change_event_id=row["change_event_id"])

    def _check_change_turn(self, row: sqlite3.Row, body: JsonObject) -> None:
        event = self.get_change_event(row["change_event_id"])
        if event is None:
            raise StoreError("Ход ссылается на отсутствующий инженерный исход")
        receipt = cast(JsonObject, event["receipt"])
        if (
            row["request_json"] != canonical_json(event["event"])
            or receipt["turn_id"] != row["turn_id"]
            or receipt["accepted_seq"] != row["accepted_seq"]
            or cast(JsonObject, receipt["conversation_ref"])["conversation_id"]
            != row["conversation_id"]
        ):
            raise StoreError("Ход не соответствует инженерному событию")
        notice = self._notice_text(self._row(row))
        if notice is not None:
            if row["state"] not in ("queued", "cancelled", "answered"):
                raise StoreError(
                    "Уведомление об исходе не может быть незавершённым вызовом модели"
                )
            if row["state"] == "answered" and (
                body["output"] != failure_output(notice)
                or body["reply"]
                != {
                    "id": sc_reply_id(
                        self.provider_instance_id,
                        row["conversation_id"],
                        row["turn_id"],
                    ),
                    "text": notice,
                }
            ):
                raise StoreError("Служебное уведомление об исходе изменилось")

    @staticmethod
    def _notice_text(row: SCTurnRow) -> str | None:
        if row.source_kind == "change_outcome":
            return cast(str | None, cast(JsonObject, row.event)["message_text"])
        return ConversationStore._notice_text(row)

    def accept_change(self, event: JsonObject, source: JsonObject) -> JsonObject:
        o.validate_assistant_change_event(event)
        checked_source(event, source, self.change_identity)
        request = canonical_json(event)
        raw_source = canonical_json(source)
        with _immediate_transaction(self._conn) as connection:
            existing = self.get_change_event(str(event["event_id"]))
            if existing is not None:
                if existing["request_sha256"] != e.change_sha256(event):
                    raise ServiceError(
                        "change_event_conflict",
                        "Событие уже принято с другими байтами",
                        {},
                    )
                return cast(JsonObject, existing["receipt"])
            conversation_id = str(
                cast(JsonObject, event["conversation_ref"])["conversation_id"]
            )
            conversation = connection.execute(
                "SELECT last_accepted_seq FROM conversations WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                raise ServiceError(
                    "conversation_not_found", "Разговор для исхода не найден", {}
                )
            turn_id = str(uuid.uuid4())
            seq = conversation["last_accepted_seq"] + 1
            receipt = o.validate_assistant_change_receipt(
                {
                    "event_id": event["event_id"],
                    "event_sha256": e.change_sha256(event),
                    "conversation_ref": event["conversation_ref"],
                    "outcome_ref": event["outcome_ref"],
                    "route_ref": event["route_ref"],
                    "turn_id": turn_id,
                    "accepted_seq": seq,
                }
            )
            connection.execute(
                "INSERT INTO change_events VALUES (?,?,?,?,?,?)",
                (
                    event["event_id"],
                    request,
                    receipt["event_sha256"],
                    canonical_json(receipt),
                    raw_source,
                    e.change_sha256(source),
                ),
            )
            connection.execute(
                "INSERT INTO turns(turn_id,conversation_id,source_kind,change_event_id,accepted_seq,request_json,request_sha256,requested_mode,effective_mode,admission_result,state,handoff,body_json) VALUES (?,?,'change_outcome',?,?,?,?,'queued','queued','queued','queued','none',?)",
                (
                    turn_id,
                    conversation_id,
                    event["event_id"],
                    seq,
                    request,
                    receipt["event_sha256"],
                    canonical_json(_new_sc_body()),
                ),
            )
            connection.execute(
                "UPDATE conversations SET last_accepted_seq=? WHERE conversation_id=?",
                (seq, conversation_id),
            )
            return receipt
