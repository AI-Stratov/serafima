"""SQLite store for suggestion cards, quiet state, and feedback journal."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    command_fingerprint,
    immediate_transaction,
    open_plugin_sqlite,
)

from serafima_suggestions.contracts import (
    CardState,
    MutateAction,
    MutateRequest,
    PublishRequest,
    ReconcileSourceRequest,
    ResolveDedupeRequest,
    Urgency,
)


class SuggestionsStore:
    def __init__(self, state_dir: Path) -> None:
        self._db_path = Path(state_dir) / "suggestions.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore()

    def open(self) -> None:
        conn = open_plugin_sqlite(self._db_path)
        with immediate_transaction(conn):
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS suggestions (
                    suggestion_id TEXT PRIMARY KEY,
                    dedupe_key TEXT NOT NULL,
                    revision_key TEXT NOT NULL,
                    source_kind TEXT NOT NULL,
                    project_key TEXT,
                    urgency TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    why_now TEXT NOT NULL,
                    evidence_links_json TEXT NOT NULL,
                    actions_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT,
                    snoozed_until TEXT,
                    close_reason TEXT,
                    UNIQUE(dedupe_key, revision_key)
                )
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(suggestions)").fetchall()
            }
            if "meeting_json" not in cols:
                conn.execute("ALTER TABLE suggestions ADD COLUMN meeting_json TEXT")
            if "close_reason" not in cols:
                conn.execute("ALTER TABLE suggestions ADD COLUMN close_reason TEXT")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS feedback_journal (
                    feedback_id TEXT PRIMARY KEY,
                    suggestion_id TEXT NOT NULL,
                    dedupe_key TEXT NOT NULL,
                    source_kind TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    note TEXT,
                    rule_candidate_id TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
                """
            )
            self._receipts.ensure_schema(conn)
            conn.execute("DELETE FROM runtime_meta WHERE key = 'degraded_reason'")
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("unavailable", "Хранилище саджешенов не открыто", {})
        return self._conn

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> JsonObject:
        return {
            "suggestion_id": row["suggestion_id"],
            "dedupe_key": row["dedupe_key"],
            "revision_key": row["revision_key"],
            "source_kind": row["source_kind"],
            "project_key": row["project_key"],
            "urgency": row["urgency"],
            "title": row["title"],
            "summary": row["summary"],
            "why_now": row["why_now"],
            "evidence_links": json.loads(row["evidence_links_json"]),
            "actions": json.loads(row["actions_json"]),
            **(
                {"meeting": json.loads(row["meeting_json"])}
                if row["meeting_json"]
                else {}
            ),
            "state": row["state"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "snoozed_until": row["snoozed_until"],
        }

    def _meta_get(self, key: str) -> str | None:
        conn = self._require()
        row = conn.execute(
            "SELECT value FROM runtime_meta WHERE key = ?", (key,)
        ).fetchone()
        return cast(str | None, row["value"]) if row is not None else None

    def _meta_set(self, conn: sqlite3.Connection, key: str, value: str | None) -> None:
        if value is None:
            conn.execute("DELETE FROM runtime_meta WHERE key = ?", (key,))
        else:
            conn.execute(
                """
                INSERT INTO runtime_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def lookup_request(self, request_id: str) -> JsonObject:
        conn = self._require()
        exists, _, receipt = self._receipts.lookup(conn, request_id)
        if not exists or receipt is None:
            return {"status": "unknown", "request_id": request_id}
        return receipt

    def publish(self, request: PublishRequest) -> tuple[JsonObject, bool]:
        meeting_json = (
            json.dumps(request.meeting, ensure_ascii=False) if request.meeting else None
        )
        conn = self._require()
        with immediate_transaction(conn):
            existing = conn.execute(
                "SELECT * FROM suggestions WHERE dedupe_key = ? AND revision_key = ?",
                (request.dedupe_key, request.revision_key),
            ).fetchone()
            if existing is not None:
                can_reopen = existing["state"] != CardState.OPEN.value and (
                    existing["close_reason"] == "reconciled"
                    or existing["state"] == CardState.SUPERSEDED.value
                )
                if can_reopen and request.urgency is not Urgency.SILENT_STATUS:
                    now = datetime.now(UTC).isoformat()
                    conn.execute(
                        """
                        UPDATE suggestions
                        SET state = ?, updated_at = ?
                        WHERE dedupe_key = ? AND state = ? AND suggestion_id != ?
                        """,
                        (
                            CardState.SUPERSEDED.value,
                            now,
                            request.dedupe_key,
                            CardState.OPEN.value,
                            existing["suggestion_id"],
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE suggestions
                        SET source_kind = ?, project_key = ?, urgency = ?, title = ?,
                            summary = ?, why_now = ?, evidence_links_json = ?, actions_json = ?,
                            state = ?, close_reason = NULL, updated_at = ?, expires_at = ?, meeting_json = ?
                        WHERE suggestion_id = ?
                        """,
                        (
                            request.source_kind,
                            request.project_key,
                            request.urgency.value,
                            request.title,
                            request.summary,
                            request.why_now,
                            json.dumps(
                                list(request.evidence_links), ensure_ascii=False
                            ),
                            json.dumps(list(request.actions), ensure_ascii=False),
                            CardState.OPEN.value,
                            now,
                            request.expires_at,
                            meeting_json,
                            existing["suggestion_id"],
                        ),
                    )
                    self._meta_set(conn, "quiet_summary", None)
                    reopened = conn.execute(
                        "SELECT * FROM suggestions WHERE suggestion_id = ?",
                        (existing["suggestion_id"],),
                    ).fetchone()
                    return self._row_to_card(reopened), False
                return self._row_to_card(existing), True

            now = datetime.now(UTC).isoformat()
            conn.execute(
                """
                UPDATE suggestions
                SET state = ?, updated_at = ?
                WHERE dedupe_key = ? AND state = ?
                """,
                (
                    CardState.SUPERSEDED.value,
                    now,
                    request.dedupe_key,
                    CardState.OPEN.value,
                ),
            )

            is_silent = request.urgency is Urgency.SILENT_STATUS
            state = CardState.DISMISSED if is_silent else CardState.OPEN
            suggestion_id = f"sug-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO suggestions (
                    suggestion_id, dedupe_key, revision_key, source_kind, project_key,
                    urgency, title, summary, why_now, evidence_links_json, actions_json,
                    state, created_at, updated_at, expires_at, meeting_json, snoozed_until
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    suggestion_id,
                    request.dedupe_key,
                    request.revision_key,
                    request.source_kind,
                    request.project_key,
                    request.urgency.value,
                    request.title,
                    request.summary,
                    request.why_now,
                    json.dumps(list(request.evidence_links), ensure_ascii=False),
                    json.dumps(list(request.actions), ensure_ascii=False),
                    state.value,
                    now,
                    now,
                    request.expires_at,
                    meeting_json,
                ),
            )
            if is_silent and request.update_quiet_summary:
                self._meta_set(conn, "quiet_summary", request.summary)
            elif not is_silent:
                self._meta_set(conn, "quiet_summary", None)
            row = conn.execute(
                "SELECT * FROM suggestions WHERE suggestion_id = ?",
                (suggestion_id,),
            ).fetchone()
            return self._row_to_card(row), False

    def expire_stale(self) -> None:
        conn = self._require()
        now = datetime.now(UTC).isoformat()
        has_expired = conn.execute(
            """
            SELECT 1 FROM suggestions
            WHERE state = ? AND expires_at IS NOT NULL AND expires_at <= ?
            LIMIT 1
            """,
            (CardState.OPEN.value, now),
        ).fetchone()
        if has_expired is not None:
            with immediate_transaction(conn):
                conn.execute(
                    """
                    UPDATE suggestions
                    SET state = ?, updated_at = ?
                    WHERE state = ? AND expires_at IS NOT NULL AND expires_at <= ?
                    """,
                    (CardState.EXPIRED.value, now, CardState.OPEN.value, now),
                )

    def resolve_by_dedupe(self, request: ResolveDedupeRequest) -> JsonObject:
        conn = self._require()
        now = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            cursor = conn.execute(
                """
                UPDATE suggestions
                SET state = ?, close_reason = ?, updated_at = ?
                WHERE dedupe_key = ? AND state = ?
                """,
                (
                    request.state.value,
                    "resolved",
                    now,
                    request.dedupe_key,
                    CardState.OPEN.value,
                ),
            )
            closed = cursor.rowcount
        return {
            "dedupe_key": request.dedupe_key,
            "state": request.state.value,
            "closed": closed,
        }

    def reconcile_source(self, request: ReconcileSourceRequest) -> JsonObject:
        conn = self._require()
        now = datetime.now(UTC).isoformat()
        open_rows = conn.execute(
            """
            SELECT suggestion_id, dedupe_key FROM suggestions
            WHERE source_kind = ? AND state = ? AND (? IS NULL OR project_key = ?)
            """,
            (
                request.source_kind,
                CardState.OPEN.value,
                request.project_key,
                request.project_key,
            ),
        ).fetchall()
        stale = [
            row
            for row in open_rows
            if (
                request.dedupe_prefix is None
                or cast(str, row["dedupe_key"]).startswith(request.dedupe_prefix)
            )
            and cast(str, row["dedupe_key"]) not in request.active_dedupe_keys
        ]
        closed_keys = sorted({cast(str, row["dedupe_key"]) for row in stale})
        if stale:
            with immediate_transaction(conn):
                conn.executemany(
                    "UPDATE suggestions SET state = ?, close_reason = ?, updated_at = ? WHERE suggestion_id = ?",
                    [
                        (
                            request.state.value,
                            "reconciled",
                            now,
                            cast(str, row["suggestion_id"]),
                        )
                        for row in stale
                    ],
                )
        return {
            "source_kind": request.source_kind,
            "state": request.state.value,
            "closed": len(stale),
            "closed_keys": closed_keys,
        }

    def open_cards(self, limit: int) -> tuple[list[JsonObject], int]:
        conn = self._require()
        now = datetime.now(UTC).isoformat()
        rows = conn.execute(
            """
            SELECT * FROM suggestions
            WHERE state = ?
              AND urgency != ?
              AND (snoozed_until IS NULL OR snoozed_until <= ?)
            ORDER BY
              CASE urgency WHEN 'urgent' THEN 0 ELSE 1 END ASC,
              created_at DESC,
              suggestion_id ASC
            """,
            (CardState.OPEN.value, Urgency.SILENT_STATUS.value, now),
        ).fetchall()
        total_open = len(rows)
        return [self._row_to_card(row) for row in rows[:limit]], total_open

    def mutate(self, request: MutateRequest) -> JsonObject:
        conn = self._require()
        fp = command_fingerprint(
            "mutate",
            request.suggestion_id,
            request.action.value,
            request.snooze_minutes if request.action is MutateAction.SNOOZE else None,
        )
        with immediate_transaction(conn):
            cached = self._receipts.check(
                conn,
                request.request_id,
                fp,
                conflict_message="request_id уже использован с другим действием",
            )
            if cached is not None:
                return cached
            row = conn.execute(
                "SELECT * FROM suggestions WHERE suggestion_id = ?",
                (request.suggestion_id,),
            ).fetchone()
            if row is None:
                raise ServiceError(
                    "not_found", f"Саджешен не найден: {request.suggestion_id}", {}
                )
            now_dt = datetime.now(UTC)
            now = now_dt.isoformat()
            if request.action is MutateAction.DISMISS:
                conn.execute(
                    "UPDATE suggestions SET state = ?, close_reason = ?, updated_at = ? WHERE suggestion_id = ?",
                    (CardState.DISMISSED.value, "user", now, request.suggestion_id),
                )
            elif request.action is MutateAction.MARK_ACTED:
                conn.execute(
                    "UPDATE suggestions SET state = ?, close_reason = ?, updated_at = ? WHERE suggestion_id = ?",
                    (CardState.ACTED.value, "user", now, request.suggestion_id),
                )
            else:
                snoozed_until = (
                    now_dt + timedelta(minutes=request.snooze_minutes)
                ).isoformat()
                conn.execute(
                    "UPDATE suggestions SET snoozed_until = ?, updated_at = ? WHERE suggestion_id = ?",
                    (snoozed_until, now, request.suggestion_id),
                )
            updated = conn.execute(
                "SELECT * FROM suggestions WHERE suggestion_id = ?",
                (request.suggestion_id,),
            ).fetchone()
            response: JsonObject = {"status": "ok", "card": self._row_to_card(updated)}
            self._receipts.save(conn, request.request_id, response, fingerprint=fp)
            return response

    def get_card(self, suggestion_id: str) -> JsonObject:
        conn = self._require()
        row = conn.execute(
            "SELECT * FROM suggestions WHERE suggestion_id = ?",
            (suggestion_id,),
        ).fetchone()
        if row is None:
            raise ServiceError("not_found", f"Саджешен не найден: {suggestion_id}", {})
        return self._row_to_card(row)

    def reserve_feedback_receipt(
        self, request_id: str, fingerprint: str
    ) -> JsonObject | None:
        conn = self._require()
        return self._receipts.reserve(
            conn,
            request_id,
            fingerprint,
            conflict_message="request_id уже использован с другим отзывом",
            in_progress_message="Отзыв уже сохраняется",
        )

    def clear_feedback_receipt(self, request_id: str, fingerprint: str) -> None:
        conn = self._require()
        self._receipts.clear_pending(conn, request_id, fingerprint)

    def save_feedback(
        self,
        *,
        request_id: str | None,
        fingerprint: str = "",
        suggestion_id: str,
        dedupe_key: str,
        source_kind: str,
        verdict: str,
        note: str | None,
        rule_candidate_id: str | None,
        rule_candidate: JsonObject | None = None,
    ) -> JsonObject:
        conn = self._require()
        feedback_id = f"fb-{uuid.uuid4().hex[:12]}"
        now = datetime.now(UTC).isoformat()
        entry: JsonObject = {
            "feedback_id": feedback_id,
            "suggestion_id": suggestion_id,
            "dedupe_key": dedupe_key,
            "source_kind": source_kind,
            "verdict": verdict,
            "note": note,
            "rule_candidate_id": rule_candidate_id,
            "created_at": now,
        }
        response: JsonObject = {"status": "ok", "feedback": entry}
        if rule_candidate is not None:
            response["rule_candidate"] = rule_candidate
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO feedback_journal (
                    feedback_id, suggestion_id, dedupe_key, source_kind,
                    verdict, note, rule_candidate_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedback_id,
                    suggestion_id,
                    dedupe_key,
                    source_kind,
                    verdict,
                    note,
                    rule_candidate_id,
                    now,
                ),
            )
            self._receipts.upsert(conn, request_id, response, fingerprint=fingerprint)
        return response

    def list_feedback(self, limit: int) -> list[JsonObject]:
        conn = self._require()
        rows = conn.execute(
            "SELECT * FROM feedback_journal ORDER BY created_at DESC, feedback_id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "feedback_id": row["feedback_id"],
                "suggestion_id": row["suggestion_id"],
                "dedupe_key": row["dedupe_key"],
                "source_kind": row["source_kind"],
                "verdict": row["verdict"],
                "note": row["note"],
                "rule_candidate_id": row["rule_candidate_id"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_quiet_until(self) -> str | None:
        return self._meta_get("quiet_until")

    def get_quiet_summary(self) -> str | None:
        return self._meta_get("quiet_summary")

    def get_degraded_reason(self) -> str | None:
        return self._meta_get("degraded_reason")

    def set_degraded_reason(self, reason: str | None) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            self._meta_set(conn, "degraded_reason", reason)

    def set_quiet(self, request_id: str | None, minutes: int) -> JsonObject:
        conn = self._require()
        fp = command_fingerprint("quiet", minutes)
        with immediate_transaction(conn):
            cached = self._receipts.check(
                conn,
                request_id,
                fp,
                conflict_message="request_id уже использован с другим временем тихого режима",
            )
            if cached is not None:
                return cached
            quiet_until: str | None = None
            if minutes > 0:
                quiet_until = (
                    datetime.now(UTC) + timedelta(minutes=minutes)
                ).isoformat()
            self._meta_set(conn, "quiet_until", quiet_until)
            response: JsonObject = {"status": "ok", "quiet_until": quiet_until}
            self._receipts.save(conn, request_id, response, fingerprint=fp)
            return response
