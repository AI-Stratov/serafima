from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk import validate_offer_input

SCHEMA_VERSION = 1
_SCHEMA = (
    """
    CREATE TABLE receipts (
      message_id TEXT PRIMARY KEY NOT NULL,
      intent_json TEXT NOT NULL,
      intent_sha256 TEXT NOT NULL,
      receipt_json TEXT NOT NULL
    )
    """,
)


class StoreUnavailable(Exception):
    pass


def _intent_sha256(payload: JsonObject) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class ReceiptStore:
    def __init__(
        self,
        state_dir: Path,
        gateway_instance: str,
        destinations: frozenset[str] | None,
    ) -> None:
        self._instance = gateway_instance
        self._destinations = destinations
        state_dir.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(
                state_dir / "delivery-receipts.sqlite3",
                isolation_level=None,
                timeout=0,
            )
            self._conn = conn
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            self._init_schema(conn)
            self._validate_rows(conn)
        except sqlite3.Error as exc:
            self.close()
            raise StoreUnavailable(str(exc)) from exc
        except BaseException:
            self.close()
            raise

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if version == 0:
            if tables:
                raise StoreUnavailable("база не пуста, но user_version=0")
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(_SCHEMA[0])
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise StoreUnavailable(str(exc)) from exc
        elif version == SCHEMA_VERSION:
            if "receipts" not in tables:
                raise StoreUnavailable(f"схема user_version={version} неполна")
        else:
            raise StoreUnavailable(f"неизвестная версия базы: {version}")

    def _validate_rows(self, conn: sqlite3.Connection) -> None:
        for row in conn.execute(
            "SELECT message_id, intent_json, intent_sha256, receipt_json FROM receipts"
        ):
            try:
                intent = json.loads(row["intent_json"])
                receipt = json.loads(row["receipt_json"])
                if not isinstance(receipt, dict):
                    raise ValueError("receipt_json должен быть объектом")
                validate_offer_input(intent, "intent")
            except (ValueError, ConfigError) as exc:
                raise StoreUnavailable(f"row {row['message_id']}: {exc}") from exc
            message_id = intent["message_id"]
            if message_id != row["message_id"]:
                raise StoreUnavailable(
                    f"row {row['message_id']}: intent_json другого message_id"
                )
            if (
                self._destinations is not None
                and intent["target"]["destination"] not in self._destinations
            ):
                raise StoreUnavailable(
                    f"row {row['message_id']}: target вне configured conversations"
                )
            digest = _intent_sha256(intent)
            if digest != row["intent_sha256"]:
                raise StoreUnavailable(f"row {row['message_id']}: hash не сходится")
            if (
                canonical_json(intent) != row["intent_json"]
                or receipt.get("message_id") != message_id
                or receipt.get("handoff") != "accepted"
                or receipt.get("channel") != "not_observed"
                or receipt.get("intent_sha256") != digest
                or receipt.get("receipt_ref") != f"text:{self._instance}:{message_id}"
            ):
                raise StoreUnavailable(
                    f"row {row['message_id']}: receipt не соответствует intent"
                )

    def offer(
        self, payload: JsonObject, *, destinations: frozenset[str] | None = None
    ) -> JsonObject:
        try:
            validated = validate_offer_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        allowed = self._destinations if self._destinations is not None else destinations
        if allowed is None or validated["target"]["destination"] not in allowed:
            raise ServiceError("not_found", "target вне configured conversations", {})
        digest = _intent_sha256(validated)
        receipt: JsonObject = {
            "message_id": validated["message_id"],
            "handoff": "accepted",
            "channel": "not_observed",
            "intent_sha256": digest,
            "receipt_ref": f"text:{self._instance}:{validated['message_id']}",
        }
        intent_json = canonical_json(validated)
        receipt_json = canonical_json(receipt)
        conn = self._conn
        if conn is None:
            raise StoreUnavailable("receipt store закрыт")
        try:
            existing = conn.execute(
                "SELECT intent_sha256, receipt_json FROM receipts WHERE message_id = ?",
                (validated["message_id"],),
            ).fetchone()
            if existing is not None:
                if existing["intent_sha256"] != digest:
                    raise ServiceError(
                        "message_id_conflict",
                        "message_id уже принят с другим intent",
                        {},
                    )
                return json.loads(existing["receipt_json"])
            conn.execute("BEGIN IMMEDIATE")
            try:
                locked = conn.execute(
                    "SELECT intent_sha256 FROM receipts WHERE message_id = ?",
                    (validated["message_id"],),
                ).fetchone()
                if locked is not None and locked["intent_sha256"] != digest:
                    raise ServiceError(
                        "message_id_conflict",
                        "message_id уже принят с другим intent",
                        {},
                    )
                if locked is None:
                    conn.execute(
                        "INSERT INTO receipts(message_id, intent_json, intent_sha256,"
                        " receipt_json) VALUES (?, ?, ?, ?)",
                        (validated["message_id"], intent_json, digest, receipt_json),
                    )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            return receipt
        except sqlite3.Error as exc:
            raise StoreUnavailable(str(exc)) from exc

    def lookup(self, payload: JsonObject) -> JsonObject:
        if not isinstance(payload, dict) or set(payload) != {"message_id"}:
            raise ServiceError("bad_request", "input должен быть {message_id}", {})
        message_id = payload["message_id"]
        if not isinstance(message_id, str) or not message_id:
            raise ServiceError(
                "bad_request", "message_id должен быть непустой строкой", {}
            )
        conn = self._conn
        if conn is None:
            raise StoreUnavailable("receipt store закрыт")
        try:
            row = conn.execute(
                "SELECT receipt_json FROM receipts WHERE message_id = ?", (message_id,)
            ).fetchone()
        except sqlite3.Error as exc:
            raise StoreUnavailable(str(exc)) from exc
        if row is None:
            return {"message_id": message_id, "receipt": None, "lookup": "not_found"}
        return {
            "message_id": message_id,
            "receipt": json.loads(row["receipt_json"]),
            "lookup": "found",
        }

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
