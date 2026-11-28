"""SQLite WAL append-only store for memory_units, engine_cursors, and extraction_cache."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.contracts.memory import (
    TRUST_TIER_RANK,
    TrustTier,
    canonical_entity_key,
    generate_uuidv7,
    validate_memory_unit,
)
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_memory_sqlite,
)

from serafima_memory_ledger.sanitize import (
    canonical_content_hash,
    compute_idempotency_key,
)

REDACTED_MARKER = "[REDACTED]"


class MemoryLedgerStore:
    """Append-only canonical SQLite store owning memory_units, cursors, and extraction_cache."""

    def __init__(self, state_dir: Path) -> None:
        self._db_path = Path(state_dir) / "memory_ledger.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore(table="command_receipts")

    @property
    def db_path(self) -> Path:
        return self._db_path

    def open(self) -> None:
        conn = open_memory_sqlite(self._db_path)
        with immediate_transaction(conn):
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_units (
                    seq               INTEGER PRIMARY KEY AUTOINCREMENT,
                    unit_id           TEXT    NOT NULL UNIQUE,
                    unit_type         TEXT    NOT NULL CHECK (unit_type IN ('observation', 'correction', 'rule', 'tombstone')),
                    occurred_at       INTEGER NOT NULL,
                    observed_at       INTEGER NOT NULL,
                    valid_until       INTEGER,
                    trust_tier        TEXT    NOT NULL CHECK (trust_tier IN ('user_explicit', 'system_of_record', 'team_peer', 'untrusted_ext')),
                    content_role      TEXT    NOT NULL CHECK (content_role IN ('human_user', 'human_peer', 'artifact', 'system_bot')),
                    source_system     TEXT    NOT NULL,
                    source_uri        TEXT    NOT NULL,
                    external_id       TEXT    NOT NULL,
                    author_id         TEXT,
                    idempotency_key   TEXT    NOT NULL UNIQUE,
                    content_hash      TEXT    NOT NULL,
                    target_unit_id    TEXT,
                    supersedes_key    TEXT,
                    entity_refs_json  TEXT    NOT NULL DEFAULT '[]',
                    provenance_json   TEXT    NOT NULL DEFAULT '{}',
                    body_raw          TEXT    NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_units_type_seq ON memory_units(unit_type, seq)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_units_occurred ON memory_units(occurred_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_units_content_hash ON memory_units(content_hash)"
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_units_target
                ON memory_units(target_unit_id)
                WHERE target_unit_id IS NOT NULL
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_units_trust_seq ON memory_units(trust_tier, seq)"
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_memory_units_no_delete
                BEFORE DELETE ON memory_units
                BEGIN
                    SELECT RAISE(ABORT, 'memory_units is append-only; append a tombstone unit instead');
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_memory_units_no_body_mutate
                BEFORE UPDATE ON memory_units
                WHEN NEW.body_raw != '[REDACTED]'
                BEGIN
                    SELECT RAISE(ABORT, 'memory_units is append-only; only emergency redaction may overwrite body_raw');
                END
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS engine_cursors (
                    engine_id         TEXT    PRIMARY KEY,
                    schema_version    INTEGER NOT NULL,
                    last_applied_seq  INTEGER NOT NULL DEFAULT 0,
                    watermark_ts      INTEGER NOT NULL,
                    status            TEXT    NOT NULL CHECK (status IN ('ready', 'replaying', 'degraded', 'failed')),
                    config_hash       TEXT    NOT NULL,
                    error_detail      TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS extraction_cache (
                    cache_key         TEXT    PRIMARY KEY,
                    content_hash      TEXT    NOT NULL,
                    extractor_kind    TEXT    NOT NULL,
                    model_id          TEXT    NOT NULL,
                    prompt_version    TEXT    NOT NULL,
                    payload_blob      BLOB    NOT NULL,
                    token_cost_in     INTEGER NOT NULL DEFAULT 0,
                    token_cost_out    INTEGER NOT NULL DEFAULT 0,
                    created_at        INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_cache_hash_kind
                ON extraction_cache(content_hash, extractor_kind)
                """
            )
            self._receipts.ensure_schema(conn)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("unavailable", "MemoryLedger не открыт", {})
        return self._conn

    @staticmethod
    def _row_to_unit(row: sqlite3.Row) -> JsonObject:
        unit: JsonObject = {
            "seq": int(row["seq"]),
            "unit_id": cast(str, row["unit_id"]),
            "unit_type": cast(str, row["unit_type"]),
            "occurred_at": int(row["occurred_at"]),
            "observed_at": int(row["observed_at"]),
            "valid_until": (
                None if row["valid_until"] is None else int(row["valid_until"])
            ),
            "trust_tier": cast(str, row["trust_tier"]),
            "content_role": cast(str, row["content_role"]),
            "source_system": cast(str, row["source_system"]),
            "source_uri": cast(str, row["source_uri"]),
            "external_id": cast(str, row["external_id"]),
            "author_id": cast(str | None, row["author_id"]),
            "idempotency_key": cast(str, row["idempotency_key"]),
            "content_hash": cast(str, row["content_hash"]),
            "target_unit_id": cast(str | None, row["target_unit_id"]),
            "supersedes_key": cast(str | None, row["supersedes_key"]),
            "entity_refs": json.loads(cast(str, row["entity_refs_json"])),
            "provenance": json.loads(cast(str, row["provenance_json"])),
            "body_raw": cast(str, row["body_raw"]),
        }
        return validate_memory_unit(unit, "ledger_row")

    @staticmethod
    def _validate_trust_policy(
        conn: sqlite3.Connection,
        *,
        unit_type: str,
        trust_tier: TrustTier,
        target_unit_id: str | None,
    ) -> None:
        if unit_type == "rule" and trust_tier != "user_explicit":
            raise ServiceError(
                "trust_tier_rejected",
                "Правило P0 (unit_type=rule) допускается только с trust_tier=user_explicit",
                {"unit_type": unit_type, "trust_tier": trust_tier},
            )
        if unit_type == "tombstone":
            if trust_tier not in ("user_explicit", "system_of_record"):
                raise ServiceError(
                    "trust_tier_rejected",
                    "Отзыв (tombstone) требует trust_tier user_explicit или system_of_record",
                    {"unit_type": unit_type, "trust_tier": trust_tier},
                )
            if not target_unit_id:
                raise ServiceError(
                    "bad_request",
                    "Для unit_type=tombstone требуется target_unit_id",
                    {},
                )
            target_row = conn.execute(
                "SELECT trust_tier FROM memory_units WHERE unit_id = ?",
                (target_unit_id,),
            ).fetchone()
            if target_row is not None:
                target_tier = cast(TrustTier, target_row["trust_tier"])
                if TRUST_TIER_RANK[trust_tier] < TRUST_TIER_RANK[target_tier]:
                    raise ServiceError(
                        "trust_tier_rejected",
                        "Недостаточный trust_tier для отзыва записи более высокого уровня доверия",
                        {
                            "target_trust_tier": target_tier,
                            "request_trust_tier": trust_tier,
                        },
                    )

    def _insert_unit_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        unit_type: str,
        occurred_at: int,
        observed_at: int,
        valid_until: int | None,
        trust_tier: TrustTier,
        content_role: str,
        source_system: str,
        source_uri: str,
        external_id: str,
        author_id: str | None,
        idempotency_key: str,
        content_hash: str,
        target_unit_id: str | None,
        supersedes_key: str | None,
        entity_refs: Sequence[Mapping[str, str]],
        provenance: Mapping[str, object],
        body_raw: str,
    ) -> tuple[JsonObject, bool]:
        self._validate_trust_policy(
            conn,
            unit_type=unit_type,
            trust_tier=trust_tier,
            target_unit_id=target_unit_id,
        )
        existing = conn.execute(
            "SELECT * FROM memory_units WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            if existing["content_hash"] != content_hash:
                raise ServiceError(
                    "idempotency_conflict",
                    "idempotency_key уже использован с другим содержимым",
                    {"idempotency_key": idempotency_key},
                )
            return self._row_to_unit(existing), True

        unit_id = generate_uuidv7(observed_at)
        conn.execute(
            """
            INSERT INTO memory_units (
                unit_id, unit_type, occurred_at, observed_at, valid_until,
                trust_tier, content_role, source_system, source_uri, external_id,
                author_id, idempotency_key, content_hash, target_unit_id,
                supersedes_key, entity_refs_json, provenance_json, body_raw
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                unit_id,
                unit_type,
                occurred_at,
                observed_at,
                valid_until,
                trust_tier,
                content_role,
                source_system,
                source_uri,
                external_id,
                author_id,
                idempotency_key,
                content_hash,
                target_unit_id,
                supersedes_key,
                json.dumps(list(entity_refs), ensure_ascii=False),
                json.dumps(dict(provenance), ensure_ascii=False),
                body_raw,
            ),
        )
        created = conn.execute(
            "SELECT * FROM memory_units WHERE unit_id = ?",
            (unit_id,),
        ).fetchone()
        return self._row_to_unit(created), False

    def append(
        self,
        *,
        unit_type: str,
        occurred_at: int | None,
        valid_until: int | None,
        trust_tier: TrustTier,
        content_role: str,
        source_system: str,
        source_uri: str,
        external_id: str,
        author_id: str | None,
        idempotency_key: str | None,
        target_unit_id: str | None,
        supersedes_key: str | None,
        entity_refs: Sequence[Mapping[str, str]],
        provenance: Mapping[str, object],
        body_raw: str,
        request_id: str | None = None,
    ) -> JsonObject:
        conn = self._require()
        observed_at = time.time_ns() // 1_000_000
        eff_occurred_at = observed_at if occurred_at is None else int(occurred_at)
        content_hash = canonical_content_hash(body_raw)
        idem = idempotency_key or compute_idempotency_key(
            source_system, external_id, content_hash
        )
        with immediate_transaction(conn):
            if request_id is not None:
                cached = self._receipts.check(conn, request_id, idem)
                if cached is not None:
                    return cached
            unit, deduplicated = self._insert_unit_in_tx(
                conn,
                unit_type=unit_type,
                occurred_at=eff_occurred_at,
                observed_at=observed_at,
                valid_until=valid_until,
                trust_tier=trust_tier,
                content_role=content_role,
                source_system=source_system,
                source_uri=source_uri,
                external_id=external_id,
                author_id=author_id,
                idempotency_key=idem,
                content_hash=content_hash,
                target_unit_id=target_unit_id,
                supersedes_key=supersedes_key,
                entity_refs=entity_refs,
                provenance=provenance,
                body_raw=body_raw,
            )
            response: JsonObject = {"unit": unit, "deduplicated": deduplicated}
            if request_id is not None:
                self._receipts.save(conn, request_id, response, fingerprint=idem)
            return response

    def revoke(
        self,
        *,
        unit_id: str,
        reason: str,
        author_id: str | None,
        request_id: str | None,
    ) -> JsonObject:
        conn = self._require()
        fp = hashlib.sha256(f"revoke|{unit_id}|{reason}".encode("utf-8")).hexdigest()
        with immediate_transaction(conn):
            if request_id is not None:
                cached = self._receipts.check(conn, request_id, fp)
                if cached is not None:
                    return cached
            row = conn.execute(
                "SELECT * FROM memory_units WHERE unit_id = ?",
                (unit_id,),
            ).fetchone()
            if row is None:
                raise ServiceError(
                    "not_found", f"Запись памяти не найдена: {unit_id}", {}
                )
            if cast(str, row["unit_type"]) == "tombstone":
                raise ServiceError(
                    "bad_request",
                    "Нельзя отозвать tombstone-запись",
                    {"unit_id": unit_id},
                )
            existing_tomb = conn.execute(
                """
                SELECT * FROM memory_units
                WHERE unit_type = 'tombstone' AND target_unit_id = ?
                ORDER BY seq ASC
                LIMIT 1
                """,
                (unit_id,),
            ).fetchone()
            if existing_tomb is not None:
                response: JsonObject = {
                    "unit_id": unit_id,
                    "revoked": True,
                    "already_revoked": True,
                    "tombstone_unit": self._row_to_unit(existing_tomb),
                }
                if request_id is not None:
                    self._receipts.save(conn, request_id, response, fingerprint=fp)
                return response

            now_ms = time.time_ns() // 1_000_000
            tomb_body = f"Revoked {unit_id}: {reason}"
            tomb_hash = canonical_content_hash(tomb_body)
            tomb_idem = compute_idempotency_key("memory_revoke", unit_id, "tombstone")
            tomb_unit, deduplicated = self._insert_unit_in_tx(
                conn,
                unit_type="tombstone",
                occurred_at=now_ms,
                observed_at=now_ms,
                valid_until=None,
                trust_tier="user_explicit",
                content_role="human_user",
                source_system="memory_revoke",
                source_uri=f"ledger://unit/{unit_id}",
                external_id=f"revoke:{unit_id}",
                author_id=author_id,
                idempotency_key=tomb_idem,
                content_hash=tomb_hash,
                target_unit_id=unit_id,
                supersedes_key=None,
                entity_refs=(),
                provenance={"revoked_target": unit_id, "revoke_reason": reason},
                body_raw=tomb_body,
            )
            response = {
                "unit_id": unit_id,
                "revoked": True,
                "already_revoked": deduplicated,
                "tombstone_unit": tomb_unit,
            }
            if request_id is not None:
                self._receipts.save(conn, request_id, response, fingerprint=fp)
            return response

    def redact(
        self,
        *,
        target_unit_id: str,
        reason: str,
        author_id: str | None,
        request_id: str | None,
    ) -> JsonObject:
        conn = self._require()
        fp = hashlib.sha256(
            f"redact|{target_unit_id}|{reason}".encode("utf-8")
        ).hexdigest()
        with immediate_transaction(conn):
            if request_id is not None:
                cached = self._receipts.check(conn, request_id, fp)
                if cached is not None:
                    return cached
            row = conn.execute(
                "SELECT * FROM memory_units WHERE unit_id = ?",
                (target_unit_id,),
            ).fetchone()
            if row is None:
                raise ServiceError(
                    "not_found", f"Запись памяти не найдена: {target_unit_id}", {}
                )
            existing_prov = json.loads(cast(str, row["provenance_json"]))
            already_redacted = (
                cast(str, row["body_raw"]) == REDACTED_MARKER
                and isinstance(existing_prov, dict)
                and existing_prov.get("redacted") is True
            )
            if already_redacted:
                existing_tomb = conn.execute(
                    """
                    SELECT * FROM memory_units
                    WHERE unit_type = 'tombstone' AND target_unit_id = ?
                    ORDER BY CASE WHEN source_system = 'memory_redact' THEN 0 ELSE 1 END,
                             seq DESC
                    LIMIT 1
                    """,
                    (target_unit_id,),
                ).fetchone()
                if existing_tomb is not None:
                    response: JsonObject = {
                        "redacted_unit_id": target_unit_id,
                        "tombstone_unit": self._row_to_unit(existing_tomb),
                    }
                    if request_id is not None:
                        self._receipts.save(conn, request_id, response, fingerprint=fp)
                    return response

            now_ms = time.time_ns() // 1_000_000
            clean_provenance: dict[str, object] = {
                "redacted": True,
                "redacted_at": now_ms,
                "redact_reason": reason,
            }
            conn.execute(
                """
                UPDATE memory_units
                SET body_raw = ?, provenance_json = ?
                WHERE unit_id = ?
                """,
                (
                    REDACTED_MARKER,
                    json.dumps(clean_provenance, ensure_ascii=False),
                    target_unit_id,
                ),
            )
            receipt_rows = conn.execute(
                """
                SELECT request_id, response_json
                FROM command_receipts
                WHERE response_json LIKE ?
                """,
                (f"%{target_unit_id}%",),
            ).fetchall()
            for rrow in receipt_rows:
                try:
                    parsed = json.loads(cast(str, rrow["response_json"]))
                except ValueError:
                    continue
                if (
                    isinstance(parsed, dict)
                    and isinstance(parsed.get("unit"), dict)
                    and parsed["unit"].get("unit_id") == target_unit_id
                ):
                    parsed["unit"]["body_raw"] = REDACTED_MARKER
                    parsed["unit"]["provenance"] = dict(clean_provenance)
                    conn.execute(
                        "UPDATE command_receipts SET response_json = ? WHERE request_id = ?",
                        (json.dumps(parsed, ensure_ascii=False), rrow["request_id"]),
                    )
            tomb_body = f"Redacted {target_unit_id}: {reason}"
            tomb_hash = canonical_content_hash(tomb_body)
            tomb_idem = compute_idempotency_key(
                "memory_redact",
                target_unit_id,
                "tombstone",
            )
            existing_redact_tomb = conn.execute(
                """
                SELECT * FROM memory_units
                WHERE unit_type = 'tombstone'
                  AND target_unit_id = ?
                  AND source_system = 'memory_redact'
                ORDER BY seq DESC
                LIMIT 1
                """,
                (target_unit_id,),
            ).fetchone()
            if existing_redact_tomb is not None:
                tomb_unit = self._row_to_unit(existing_redact_tomb)
            else:
                tomb_unit, _ = self._insert_unit_in_tx(
                    conn,
                    unit_type="tombstone",
                    occurred_at=now_ms,
                    observed_at=now_ms,
                    valid_until=None,
                    trust_tier="user_explicit",
                    content_role="human_user",
                    source_system="memory_redact",
                    source_uri=f"ledger://unit/{target_unit_id}",
                    external_id=f"redact:{target_unit_id}",
                    author_id=author_id,
                    idempotency_key=tomb_idem,
                    content_hash=tomb_hash,
                    target_unit_id=target_unit_id,
                    supersedes_key=None,
                    entity_refs=(),
                    provenance={"redacted_target": target_unit_id},
                    body_raw=tomb_body,
                )
            response = {
                "redacted_unit_id": target_unit_id,
                "tombstone_unit": tomb_unit,
            }
            if request_id is not None:
                self._receipts.save(conn, request_id, response, fingerprint=fp)
            return response

    def read_batch(self, *, after_seq: int, limit: int) -> JsonObject:
        conn = self._require()
        head_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS head_seq FROM memory_units"
        ).fetchone()
        head_seq = int(head_row["head_seq"])
        rows = conn.execute(
            "SELECT * FROM memory_units WHERE seq > ? ORDER BY seq ASC LIMIT ?",
            (after_seq, limit + 1),
        ).fetchall()
        has_more = len(rows) > limit
        page_rows = rows[:limit]
        units = [self._row_to_unit(row) for row in page_rows]
        next_after = int(page_rows[-1]["seq"]) if page_rows else after_seq
        return {
            "units": units,
            "next_after_seq": next_after,
            "has_more": has_more,
            "head_seq": head_seq,
        }

    @staticmethod
    def _is_redacted(unit: Mapping[str, object]) -> bool:
        if unit.get("body_raw") == REDACTED_MARKER:
            return True
        prov = unit.get("provenance")
        return isinstance(prov, dict) and prov.get("redacted") is True

    @staticmethod
    def _matches_scope(unit: Mapping[str, object], scope_norm: str) -> bool:
        if str(unit.get("source_system") or "").strip().lower() == scope_norm:
            return True
        prov = unit.get("provenance")
        if isinstance(prov, dict):
            for key in ("scope", "project_key", "space"):
                val = prov.get(key)
                if isinstance(val, str) and val.strip().lower() == scope_norm:
                    return True
        refs = cast("list[dict[str, str]]", unit.get("entity_refs") or [])
        for ref in refs:
            etype = ref.get("type", "").strip().lower()
            if etype in ("project", "repo", "space"):
                eid = ref.get("id", "").strip().lower()
                if eid == scope_norm or f"{etype}:{eid}" == scope_norm:
                    return True
        return False

    @staticmethod
    def _matches_entity(unit: Mapping[str, object], entity_norm: str) -> bool:
        refs = cast("list[dict[str, str]]", unit.get("entity_refs") or [])
        for ref in refs:
            if canonical_entity_key(ref) == entity_norm:
                return True
            if ref.get("id", "").strip().lower() == entity_norm:
                return True
            if ref.get("raw", "").strip().lower() == entity_norm:
                return True
        return False

    @staticmethod
    def _matches_query(unit: Mapping[str, object], query_norm: str) -> bool:
        haystacks = [
            str(unit.get("body_raw") or ""),
            str(unit.get("source_uri") or ""),
            str(unit.get("external_id") or ""),
        ]
        refs = cast("list[dict[str, str]]", unit.get("entity_refs") or [])
        for ref in refs:
            haystacks.append(ref.get("id", ""))
            haystacks.append(ref.get("raw", ""))
        return any(query_norm in part.lower() for part in haystacks if part)

    def list_units(
        self,
        *,
        scope: str | None = None,
        kind: str | None = None,
        entity: str | None = None,
        query: str | None = None,
        include_revoked: bool = False,
        include_redacted: bool = False,
        before_seq: int | None = None,
        limit: int = 20,
    ) -> JsonObject:
        conn = self._require()
        head_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS head_seq FROM memory_units"
        ).fetchone()
        head_seq = int(head_row["head_seq"])
        revoked_ids = {
            cast(str, row["target_unit_id"])
            for row in conn.execute(
                """
                SELECT DISTINCT target_unit_id
                FROM memory_units
                WHERE unit_type = 'tombstone' AND target_unit_id IS NOT NULL
                """
            ).fetchall()
        }

        clauses: list[str] = []
        params: list[object] = []
        if before_seq is not None:
            clauses.append("seq < ?")
            params.append(before_seq)
        if kind is not None:
            clauses.append("unit_type = ?")
            params.append(kind)
        elif not include_revoked:
            clauses.append("unit_type != 'tombstone'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor = conn.execute(
            f"SELECT * FROM memory_units {where_sql} ORDER BY seq DESC",
            tuple(params),
        )

        scope_norm = scope.strip().lower() if scope else None
        entity_norm = entity.strip().lower() if entity else None
        query_norm = query.strip().lower() if query else None

        matched: list[JsonObject] = []
        has_more = False
        for row in cursor:
            unit = self._row_to_unit(row)
            uid = cast(str, unit["unit_id"])
            is_redacted = self._is_redacted(unit)
            is_revoked = uid in revoked_ids
            if is_redacted and (not include_redacted or query_norm is not None):
                continue
            if is_revoked and not include_revoked:
                continue
            if scope_norm is not None and not self._matches_scope(unit, scope_norm):
                continue
            if entity_norm is not None and not self._matches_entity(unit, entity_norm):
                continue
            if query_norm is not None and not self._matches_query(unit, query_norm):
                continue

            if len(matched) == limit:
                has_more = True
                break

            prov = cast("dict[str, object]", unit["provenance"])
            safe_prov: JsonObject
            if is_redacted:
                safe_prov = cast(
                    JsonObject,
                    {
                        k: prov[k]
                        for k in ("redacted", "redacted_at", "redact_reason")
                        if k in prov
                    },
                )
                body_out = REDACTED_MARKER
            else:
                safe_prov = cast(JsonObject, dict(prov))
                body_out = cast(str, unit["body_raw"])

            matched.append(
                {
                    "seq": unit["seq"],
                    "unit_id": uid,
                    "unit_type": unit["unit_type"],
                    "occurred_at": unit["occurred_at"],
                    "observed_at": unit["observed_at"],
                    "valid_until": unit["valid_until"],
                    "trust_tier": unit["trust_tier"],
                    "content_role": unit["content_role"],
                    "source_system": unit["source_system"],
                    "source_uri": unit["source_uri"],
                    "external_id": unit["external_id"],
                    "author_id": unit["author_id"],
                    "target_unit_id": unit["target_unit_id"],
                    "supersedes_key": unit["supersedes_key"],
                    "entity_refs": unit["entity_refs"],
                    "provenance": safe_prov,
                    "body_raw": body_out,
                    "revoked": is_revoked,
                    "redacted": is_redacted,
                }
            )

        next_before = int(cast(int, matched[-1]["seq"])) if matched else before_seq
        return {
            "units": matched,
            "next_before_seq": next_before,
            "has_more": has_more,
            "head_seq": head_seq,
        }

    def get_unit(self, unit_id: str) -> JsonObject:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM memory_units WHERE unit_id = ?",
            (unit_id,),
        ).fetchone()
        if row is None:
            return {"found": False, "unit": None}
        return {"found": True, "unit": self._row_to_unit(row)}

    def status(self) -> JsonObject:
        conn = self._require()
        stats = conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(MAX(seq), 0) AS head_seq FROM memory_units"
        ).fetchone()
        cursors = conn.execute(
            "SELECT * FROM engine_cursors ORDER BY engine_id ASC"
        ).fetchall()
        cache_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM extraction_cache"
        ).fetchone()["cnt"]
        return {
            "total_units": int(stats["total"]),
            "head_seq": int(stats["head_seq"]),
            "extraction_cache_entries": int(cache_count),
            "engines": [
                {
                    "engine_id": row["engine_id"],
                    "schema_version": int(row["schema_version"]),
                    "last_applied_seq": int(row["last_applied_seq"]),
                    "watermark_ts": int(row["watermark_ts"]),
                    "status": row["status"],
                    "config_hash": row["config_hash"],
                    "error_detail": row["error_detail"],
                }
                for row in cursors
            ],
        }

    def get_cursor(self, engine_id: str) -> JsonObject:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM engine_cursors WHERE engine_id = ?",
            (engine_id,),
        ).fetchone()
        if row is None:
            return {"found": False, "cursor": None}
        return {
            "found": True,
            "cursor": {
                "engine_id": row["engine_id"],
                "schema_version": int(row["schema_version"]),
                "last_applied_seq": int(row["last_applied_seq"]),
                "watermark_ts": int(row["watermark_ts"]),
                "status": row["status"],
                "config_hash": row["config_hash"],
                "error_detail": row["error_detail"],
            },
        }

    def update_cursor(
        self,
        *,
        engine_id: str,
        schema_version: int,
        last_applied_seq: int,
        watermark_ts: int,
        status: str,
        config_hash: str,
        error_detail: str | None,
    ) -> JsonObject:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO engine_cursors (
                    engine_id, schema_version, last_applied_seq,
                    watermark_ts, status, config_hash, error_detail
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(engine_id) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    last_applied_seq = excluded.last_applied_seq,
                    watermark_ts = excluded.watermark_ts,
                    status = excluded.status,
                    config_hash = excluded.config_hash,
                    error_detail = excluded.error_detail
                """,
                (
                    engine_id,
                    schema_version,
                    last_applied_seq,
                    watermark_ts,
                    status,
                    config_hash,
                    error_detail,
                ),
            )
        return self.get_cursor(engine_id)

    @staticmethod
    def _cache_key(
        content_hash: str, extractor_kind: str, model_id: str, prompt_version: str
    ) -> str:
        raw = f"{content_hash}|{extractor_kind}|{model_id}|{prompt_version}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def cache_get(
        self,
        *,
        content_hash: str,
        extractor_kind: str,
        model_id: str,
        prompt_version: str,
    ) -> JsonObject:
        conn = self._require()
        key = self._cache_key(content_hash, extractor_kind, model_id, prompt_version)
        row = conn.execute(
            "SELECT payload_blob FROM extraction_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return {"found": False, "cache_key": key, "payload_b64": None}
        b64 = base64.b64encode(bytes(row["payload_blob"])).decode("ascii")
        return {"found": True, "cache_key": key, "payload_b64": b64}

    def cache_put(
        self,
        *,
        content_hash: str,
        extractor_kind: str,
        model_id: str,
        prompt_version: str,
        payload_b64: str,
        token_cost_in: int,
        token_cost_out: int,
    ) -> JsonObject:
        conn = self._require()
        try:
            blob = base64.b64decode(payload_b64.encode("ascii"), validate=True)
        except ValueError as exc:
            raise ServiceError(
                "bad_request", "payload_b64 должен быть корректным base64", {}
            ) from exc
        key = self._cache_key(content_hash, extractor_kind, model_id, prompt_version)
        now_ms = time.time_ns() // 1_000_000
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO extraction_cache (
                    cache_key, content_hash, extractor_kind, model_id,
                    prompt_version, payload_blob, token_cost_in, token_cost_out, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO NOTHING
                """,
                (
                    key,
                    content_hash,
                    extractor_kind,
                    model_id,
                    prompt_version,
                    blob,
                    token_cost_in,
                    token_cost_out,
                    now_ms,
                ),
            )
        return {"found": True, "cache_key": key, "payload_b64": payload_b64}

    def lookup_request(self, request_id: str) -> JsonObject:
        conn = self._require()
        exists, _, receipt = self._receipts.lookup(conn, request_id)
        if not exists or receipt is None:
            return {"status": "unknown", "request_id": request_id}
        return receipt
