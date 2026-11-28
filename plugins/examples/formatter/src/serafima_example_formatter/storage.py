from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import cast

from serafima_plugin_api import ServiceError, canonical_json
from serafima_plugin_api.context import JsonObject

SCHEMA_VERSION = 1
COMMAND_ID = "set_case"

State = tuple[str, str]


def fingerprint(instance_id: str, case: str, expected_resource_revision: str) -> str:
    material = canonical_json(
        {
            "command_id": COMMAND_ID,
            "expected_resource_revision": expected_resource_revision,
            "input": {"case": case},
            "instance_id": instance_id,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class Storage:

    def __init__(self, state_dir: Path) -> None:
        self._path = Path(state_dir) / "formatter.sqlite3"
        self._connection: sqlite3.Connection | None = None

    def open(self) -> None:
        connection = sqlite3.connect(self._path, timeout=0, isolation_level=None)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.DatabaseError as exc:
            connection.close()
            raise ServiceError("failed", f"хранилище не читается: {exc}", {}) from exc
        if version not in (0, SCHEMA_VERSION):
            connection.close()
            raise ServiceError(
                "failed",
                f"неизвестная версия хранилища: {version}",
                {},
            )
        connection.execute("PRAGMA busy_timeout = 0")
        self._connection = connection
        if version == SCHEMA_VERSION:
            return
        self._create()

    def close(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is not None:
            connection.close()

    def read_settings(self) -> State:
        row = (
            self._require().execute('SELECT "case", revision FROM settings').fetchone()
        )
        if row is None:
            raise ServiceError("failed", "настройка не инициализирована", {})
        return cast("State", tuple(row))

    def receipt(self, request_id: str) -> JsonObject | None:
        row = (
            self._require()
            .execute(
                "SELECT receipt_json FROM receipts WHERE request_id = ?", (request_id,)
            )
            .fetchone()
        )
        if row is None:
            return None
        return cast("JsonObject", json.loads(cast("str", row[0])))

    def history(self, limit: int) -> list[JsonObject]:
        rows = (
            self._require()
            .execute(
                'SELECT request_id, before_case, "case", before_revision, revision '
                "FROM history ORDER BY rowid DESC LIMIT ?",
                (limit,),
            )
            .fetchall()
        )
        return [
            {
                "request_id": request_id,
                "before_case": before_case,
                "case": case,
                "before_revision": before_revision,
                "resource_revision": revision,
            }
            for request_id, before_case, case, before_revision, revision in rows
        ]

    def set_case(
        self,
        request_id: str,
        case: str,
        expected_revision: str,
        *,
        instance_id: str,
    ) -> JsonObject:
        mark = fingerprint(instance_id, case, expected_revision)
        connection = self._require()
        try:
            connection.execute("BEGIN IMMEDIATE")
            saved = connection.execute(
                "SELECT fingerprint, receipt_json FROM receipts WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if saved is not None:
                if saved[0] != mark:
                    raise ServiceError(
                        "request_id_conflict",
                        f"request_id уже использован с другим входом: {request_id}",
                        {},
                    )
                saved_receipt = cast("JsonObject", json.loads(cast("str", saved[1])))
                connection.execute("COMMIT")
                return saved_receipt
            before_case, before_revision = cast(
                "State",
                tuple(
                    connection.execute(
                        'SELECT "case", revision FROM settings'
                    ).fetchone()
                ),
            )
            if expected_revision != before_revision:
                raise ServiceError(
                    "stale_revision",
                    "настройка изменилась",
                    {"current_resource_revision": before_revision},
                )
            changed = case != before_case
            revision = before_revision
            if changed:
                revision = f"s{int(before_revision[1:]) + 1}"
                connection.execute(
                    "INSERT INTO history (revision, request_id, before_case,"
                    ' "case", before_revision) VALUES (?, ?, ?, ?, ?)',
                    (revision, request_id, before_case, case, before_revision),
                )
                connection.execute(
                    'UPDATE settings SET "case" = ?, revision = ?', (case, revision)
                )
            receipt: JsonObject = {
                "request_id": request_id,
                "command_id": COMMAND_ID,
                "input": {"case": case},
                "before_revision": before_revision,
                "resource_revision": revision,
                "changed": changed,
                "result": {"case": case},
            }
            connection.execute(
                "INSERT INTO receipts (request_id, fingerprint, receipt_json)"
                " VALUES (?, ?, ?)",
                (request_id, mark, canonical_json(receipt)),
            )
            connection.execute("COMMIT")
            return receipt
        except sqlite3.OperationalError as exc:
            self._rollback(connection)
            raise ServiceError(
                "unavailable", f"хранилище недоступно: {exc}", {}
            ) from exc
        except sqlite3.DatabaseError as exc:
            self._rollback(connection)
            raise ServiceError("failed", f"хранилище сломано: {exc}", {}) from exc
        except ServiceError:
            self._rollback(connection)
            raise

    def _require(self) -> sqlite3.Connection:
        connection = self._connection
        if connection is None:
            raise ServiceError("failed", "хранилище не открыто", {})
        return connection

    def _create(self) -> None:
        connection = self._require()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                'CREATE TABLE settings ("case" TEXT NOT NULL, revision TEXT NOT NULL)'
            )
            connection.execute(
                "CREATE TABLE receipts (request_id TEXT PRIMARY KEY,"
                " fingerprint TEXT NOT NULL, receipt_json TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE history (revision TEXT PRIMARY KEY,"
                " request_id TEXT NOT NULL, before_case TEXT NOT NULL,"
                ' "case" TEXT NOT NULL, before_revision TEXT NOT NULL)'
            )
            connection.execute(
                'INSERT INTO settings ("case", revision) VALUES (?, ?)',
                ("preserve", "s1"),
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            connection.execute("COMMIT")
        except sqlite3.OperationalError as exc:
            self._rollback(connection)
            raise ServiceError(
                "unavailable", f"хранилище недоступно: {exc}", {}
            ) from exc
        except sqlite3.DatabaseError as exc:
            self._rollback(connection)
            raise ServiceError("failed", f"хранилище сломано: {exc}", {}) from exc

    @staticmethod
    def _rollback(connection: sqlite3.Connection) -> None:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass
