"""Deterministic FtsMemoryEngine (Engine A: SQLite WAL + FTS5 + entities + curated rules)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.contracts.memory import (
    SLOT_QUOTAS,
    TRUST_TIER_RANK,
    TRUST_TIER_WEIGHT,
    ContextItem,
    ContextPack,
    ContextPriority,
    MemoryReranker,
    MemoryUnit,
    QueryRequest,
    ScoredMemoryCandidate,
    TrustTier,
    canonical_entity_key,
    estimate_tokens,
    make_recall_tag,
    trust_tier_allowed,
)
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_memory_sqlite,
)

from serafima_memory_engine_fts.embeddings import (
    EmbeddingMode,
    LocalSemanticEmbedder,
    cosine_similarity,
)
from serafima_memory_engine_fts.query_parser import (
    STOP_WORDS,
    extract_query_entities,
    sanitize_fts5_query,
)

from serafima_plugin_sdk.contracts.memory import REDACTED_MARKER

ENGINE_ID = "engine_a_fts5_v1"
SCHEMA_VERSION = 2
RRF_K = 60.0
TOP_CANDIDATES_PER_CHANNEL = 40
MIN_CLIPPED_TOKENS = 24
MS_PER_DAY = 86_400_000.0
MIN_VECTOR_SIMILARITY = 0.25
MAX_ENTITY_INSPECT_LIMIT = 50


@dataclass(frozen=True)
class _ScoredCandidate:
    unit_id: str
    seq: int
    body_raw: str
    source_uri: str
    occurred_at: int
    trust_tier: TrustTier
    supersedes_key: str | None
    score: float


def compute_config_hash(
    embedding_mode: EmbeddingMode = "local",
    *,
    reranker_id: str | None = None,
) -> str:
    sw_digest = hashlib.sha256(
        ",".join(sorted(STOP_WORDS)).encode("utf-8")
    ).hexdigest()[:8]
    cfg = {
        "engine_id": ENGINE_ID,
        "schema_version": SCHEMA_VERSION,
        "tokenizer": "unicode61 remove_diacritics 2",
        "stop_words_sha": sw_digest,
        "rrf_k": RRF_K,
        "decay": "power_law_30d_-0.25",
        "embedding_mode": embedding_mode,
        "reranker_id": reranker_id or "none",
    }
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode("utf-8")).hexdigest()[
        :16
    ]


def _power_law_decay(age_ms: int) -> float:
    age_days = max(0.0, age_ms / MS_PER_DAY)
    return float((1.0 + age_days / 30.0) ** (-0.25))


def _role_factor(content_role: str) -> float:
    return 0.70 if content_role == "system_bot" else 1.0


def _clip_text_to_tokens(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text
    raw_bytes = text.encode("utf-8")
    byte_cap = max(12, max_tokens * 4 - 4)
    clipped = raw_bytes[:byte_cap].decode("utf-8", errors="ignore").rstrip()
    if not clipped:
        return ""
    candidate = f"{clipped}..."
    while candidate and estimate_tokens(candidate) > max_tokens:
        clipped = clipped[:-1].rstrip()
        if not clipped:
            return ""
        candidate = f"{clipped}..."
    return candidate


class FtsMemoryEngine:
    """Disposable projection engine implementing the canonical MemoryEngine protocol."""

    engine_id: str = ENGINE_ID
    schema_version: int = SCHEMA_VERSION

    def __init__(
        self,
        state_dir: Path,
        *,
        embedding_mode: EmbeddingMode = "local",
        reranker: MemoryReranker | None = None,
        preserve_conflict_pairs: bool = True,
    ) -> None:
        if embedding_mode == "remote":
            raise NotImplementedError(
                "embedding_mode='remote' не поддерживается в текущей версии"
            )
        self._db_path = Path(state_dir) / "engine_a_fts5.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._embedding_mode: EmbeddingMode = embedding_mode
        self._reranker = reranker
        self._preserve_conflict_pairs = preserve_conflict_pairs
        self._embedder = LocalSemanticEmbedder() if embedding_mode == "local" else None
        reranker_id = (
            f"{type(reranker).__module__}.{type(reranker).__qualname__}"
            if reranker is not None
            else None
        )
        self._config_hash = compute_config_hash(embedding_mode, reranker_id=reranker_id)
        self._receipts = CommandReceiptStore(table="engine_command_receipts")

    @property
    def embedding_mode(self) -> EmbeddingMode:
        return self._embedding_mode

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def config_hash(self) -> str:
        return self._config_hash

    @property
    def receipts(self) -> CommandReceiptStore:
        return self._receipts

    def open(self) -> None:
        conn = open_memory_sqlite(self._db_path)
        with immediate_transaction(conn):
            self._create_schema(conn)
            self._receipts.ensure_schema(conn)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("unavailable", "MemoryEngine FTS не открыт", {})
        return self._conn

    @staticmethod
    def _create_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projection_meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS indexed_units (
                seq               INTEGER PRIMARY KEY,
                unit_id           TEXT    NOT NULL UNIQUE,
                unit_type         TEXT    NOT NULL,
                occurred_at       INTEGER NOT NULL,
                observed_at       INTEGER NOT NULL,
                valid_until       INTEGER,
                trust_tier        TEXT    NOT NULL,
                content_role      TEXT    NOT NULL,
                source_system     TEXT    NOT NULL,
                source_uri        TEXT    NOT NULL,
                external_id       TEXT    NOT NULL,
                author_id         TEXT,
                supersedes_key    TEXT,
                target_unit_id    TEXT,
                entity_refs_json  TEXT    NOT NULL,
                entities_text     TEXT    NOT NULL,
                body_raw          TEXT    NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_indexed_supersedes
            ON indexed_units(supersedes_key, occurred_at)
            WHERE supersedes_key IS NOT NULL
            """
        )
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_units USING fts5(
                body_raw,
                entities_text,
                content='indexed_units',
                content_rowid='seq',
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS revoked_units (
                unit_id        TEXT    PRIMARY KEY,
                revoked_by_seq INTEGER NOT NULL,
                revoked_at     INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS superseded_units (
                target_unit_id       TEXT    PRIMARY KEY,
                superseded_by_seq    INTEGER NOT NULL,
                superseded_by_unit_id TEXT   NOT NULL,
                superseded_at        INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS active_rules (
                seq               INTEGER PRIMARY KEY,
                unit_id           TEXT    NOT NULL UNIQUE,
                unit_type         TEXT    NOT NULL CHECK (unit_type IN ('rule', 'correction')),
                occurred_at       INTEGER NOT NULL,
                valid_until       INTEGER,
                trust_tier        TEXT    NOT NULL CHECK (trust_tier = 'user_explicit'),
                source_uri        TEXT    NOT NULL,
                target_unit_id    TEXT,
                supersedes_key    TEXT,
                entity_keys_json  TEXT    NOT NULL DEFAULT '[]',
                body_raw          TEXT    NOT NULL,
                superseded_by_seq INTEGER,
                superseded_at     INTEGER,
                revoked_by_seq    INTEGER,
                revoked_at        INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entity_mentions (
                canonical_entity TEXT    NOT NULL,
                unit_seq         INTEGER NOT NULL,
                occurred_at      INTEGER NOT NULL,
                trust_tier       TEXT    NOT NULL,
                PRIMARY KEY (canonical_entity, unit_seq)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS unit_embeddings (
                unit_seq    INTEGER PRIMARY KEY,
                vector_json TEXT    NOT NULL,
                norm        REAL    NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_entity_mentions_lookup
            ON entity_mentions(canonical_entity, occurred_at DESC)
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO projection_meta (key, value)
            VALUES ('last_applied_seq', '0')
            """
        )

    def last_applied_seq(self) -> int:
        conn = self.require_conn()
        row = conn.execute(
            "SELECT value FROM projection_meta WHERE key = 'last_applied_seq'"
        ).fetchone()
        return int(row["value"]) if row is not None else 0

    def reset_projection(self) -> None:
        conn = self.require_conn()
        with immediate_transaction(conn):
            conn.execute("DROP TABLE IF EXISTS fts_units")
            conn.execute("DROP TABLE IF EXISTS unit_embeddings")
            conn.execute("DROP TABLE IF EXISTS entity_mentions")
            conn.execute("DROP TABLE IF EXISTS active_rules")
            conn.execute("DROP TABLE IF EXISTS superseded_units")
            conn.execute("DROP TABLE IF EXISTS revoked_units")
            conn.execute("DROP TABLE IF EXISTS indexed_units")
            conn.execute("DROP TABLE IF EXISTS projection_meta")
            self._create_schema(conn)

    @staticmethod
    def _apply_claim_unit(
        conn: sqlite3.Connection,
        unit: MemoryUnit,
        entity_keys: list[str],
        is_revoked: bool,
    ) -> None:
        if (
            unit.trust_tier != "user_explicit"
            or is_revoked
            or unit.body_raw == REDACTED_MARKER
        ):
            return
        if unit.target_unit_id is not None:
            conn.execute(
                """
                UPDATE active_rules
                SET superseded_by_seq = COALESCE(superseded_by_seq, ?),
                    superseded_at = COALESCE(superseded_at, ?)
                WHERE unit_id = ?
                """,
                (unit.seq, unit.occurred_at, unit.target_unit_id),
            )
        if unit.supersedes_key is not None:
            conn.execute(
                """
                UPDATE active_rules
                SET superseded_by_seq = COALESCE(superseded_by_seq, ?),
                    superseded_at = COALESCE(superseded_at, ?)
                WHERE supersedes_key = ? AND unit_id != ?
                """,
                (unit.seq, unit.occurred_at, unit.supersedes_key, unit.unit_id),
            )
        conn.execute(
            """
            INSERT OR IGNORE INTO active_rules (
                seq, unit_id, unit_type, occurred_at, valid_until,
                trust_tier, source_uri, target_unit_id, supersedes_key,
                entity_keys_json, body_raw
            )
            VALUES (?, ?, ?, ?, ?, 'user_explicit', ?, ?, ?, ?, ?)
            """,
            (
                unit.seq,
                unit.unit_id,
                unit.unit_type,
                unit.occurred_at,
                unit.valid_until,
                unit.source_uri,
                unit.target_unit_id,
                unit.supersedes_key,
                json.dumps(entity_keys, ensure_ascii=False),
                unit.body_raw,
            ),
        )

    def _delete_from_fts_and_index(
        self, conn: sqlite3.Connection, unit_id: str
    ) -> None:
        row = conn.execute(
            "SELECT seq, body_raw, entities_text FROM indexed_units WHERE unit_id = ?",
            (unit_id,),
        ).fetchone()
        if row is None:
            return
        seq = int(row["seq"])
        # External-content FTS5 requires deleting from fts_units before deleting the content row.
        conn.execute(
            """
            INSERT INTO fts_units(fts_units, rowid, body_raw, entities_text)
            VALUES('delete', ?, ?, ?)
            """,
            (seq, row["body_raw"], row["entities_text"]),
        )
        conn.execute("DELETE FROM unit_embeddings WHERE unit_seq = ?", (seq,))
        conn.execute("DELETE FROM indexed_units WHERE seq = ?", (seq,))
        conn.execute("DELETE FROM entity_mentions WHERE unit_seq = ?", (seq,))

    @staticmethod
    def _entity_keys(unit: MemoryUnit) -> list[str]:
        seen: set[str] = set()
        keys: list[str] = []
        for ref in unit.entity_refs:
            key = canonical_entity_key(ref)
            if key not in seen:
                seen.add(key)
                keys.append(key)
        return keys

    def _index_observation_row(
        self,
        conn: sqlite3.Connection,
        unit: MemoryUnit,
        entity_keys: list[str],
    ) -> None:
        entities_text = " ".join(
            [
                *entity_keys,
                *(ref.get("id", "") for ref in unit.entity_refs),
                *(ref.get("raw", "") for ref in unit.entity_refs),
            ]
        ).strip()
        conn.execute(
            """
            INSERT OR REPLACE INTO indexed_units (
                seq, unit_id, unit_type, occurred_at, observed_at, valid_until,
                trust_tier, content_role, source_system, source_uri, external_id,
                author_id, supersedes_key, target_unit_id, entity_refs_json,
                entities_text, body_raw
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                unit.seq,
                unit.unit_id,
                unit.unit_type,
                unit.occurred_at,
                unit.observed_at,
                unit.valid_until,
                unit.trust_tier,
                unit.content_role,
                unit.source_system,
                unit.source_uri,
                unit.external_id,
                unit.author_id,
                unit.supersedes_key,
                unit.target_unit_id,
                json.dumps(list(unit.entity_refs), ensure_ascii=False),
                entities_text,
                unit.body_raw,
            ),
        )
        conn.execute(
            """
            INSERT INTO fts_units(rowid, body_raw, entities_text)
            VALUES (?, ?, ?)
            """,
            (unit.seq, unit.body_raw, entities_text),
        )
        if self._embedding_mode != "off" and self._embedder is not None:
            embed_text = f"{unit.body_raw} {entities_text}".strip()
            vec = self._embedder.embed_one(embed_text)
            conn.execute(
                """
                INSERT OR REPLACE INTO unit_embeddings (unit_seq, vector_json, norm)
                VALUES (?, ?, ?)
                """,
                (unit.seq, json.dumps(vec, separators=(",", ":")), 1.0),
            )
        for key in entity_keys:
            conn.execute(
                """
                INSERT OR IGNORE INTO entity_mentions (
                    canonical_entity, unit_seq, occurred_at, trust_tier
                )
                VALUES (?, ?, ?, ?)
                """,
                (key, unit.seq, unit.occurred_at, unit.trust_tier),
            )

    def _supersede_matching_observations(
        self, conn: sqlite3.Connection, unit: MemoryUnit
    ) -> None:
        if unit.target_unit_id is not None:
            target = conn.execute(
                "SELECT unit_id, trust_tier FROM indexed_units WHERE unit_id = ?",
                (unit.target_unit_id,),
            ).fetchone()
            if target is not None:
                old_tier = cast(TrustTier, target["trust_tier"])
                if TRUST_TIER_RANK[old_tier] <= TRUST_TIER_RANK[unit.trust_tier]:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO superseded_units (
                            target_unit_id, superseded_by_seq, superseded_by_unit_id, superseded_at
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (unit.target_unit_id, unit.seq, unit.unit_id, unit.occurred_at),
                    )
        if unit.supersedes_key is not None:
            prior_rows = conn.execute(
                """
                SELECT unit_id, trust_tier, occurred_at
                FROM indexed_units
                WHERE supersedes_key = ? AND unit_id != ? AND occurred_at <= ?
                """,
                (unit.supersedes_key, unit.unit_id, unit.occurred_at),
            ).fetchall()
            for prior in prior_rows:
                old_tier = cast(TrustTier, prior["trust_tier"])
                if TRUST_TIER_RANK[old_tier] <= TRUST_TIER_RANK[unit.trust_tier]:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO superseded_units (
                            target_unit_id, superseded_by_seq, superseded_by_unit_id, superseded_at
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (prior["unit_id"], unit.seq, unit.unit_id, unit.occurred_at),
                    )
            newer = conn.execute(
                """
                SELECT unit_id, seq, trust_tier, occurred_at
                FROM indexed_units
                WHERE supersedes_key = ? AND unit_id != ? AND occurred_at > ?
                ORDER BY occurred_at DESC, seq DESC
                LIMIT 1
                """,
                (unit.supersedes_key, unit.unit_id, unit.occurred_at),
            ).fetchone()
            if newer is not None:
                newer_tier = cast(TrustTier, newer["trust_tier"])
                if TRUST_TIER_RANK[unit.trust_tier] <= TRUST_TIER_RANK[newer_tier]:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO superseded_units (
                            target_unit_id, superseded_by_seq, superseded_by_unit_id, superseded_at
                        )
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            unit.unit_id,
                            int(newer["seq"]),
                            str(newer["unit_id"]),
                            int(newer["occurred_at"]),
                        ),
                    )

    def apply_batch(
        self,
        units: Sequence[MemoryUnit],
        mode: Literal["live", "replay"],
    ) -> int:
        _ = mode
        conn = self.require_conn()
        ordered = sorted(units, key=lambda item: item.seq)
        with immediate_transaction(conn):
            last_seq = int(
                conn.execute(
                    "SELECT value FROM projection_meta WHERE key = 'last_applied_seq'"
                ).fetchone()["value"]
            )
            for unit in ordered:
                if unit.seq <= last_seq:
                    continue
                entity_keys = self._entity_keys(unit)
                if unit.unit_type == "tombstone":
                    if unit.target_unit_id is not None:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO revoked_units (
                                unit_id, revoked_by_seq, revoked_at
                            )
                            VALUES (?, ?, ?)
                            """,
                            (unit.target_unit_id, unit.seq, unit.occurred_at),
                        )
                        self._delete_from_fts_and_index(conn, unit.target_unit_id)
                        if (
                            unit.provenance.get("redacted_target")
                            == unit.target_unit_id
                        ):
                            conn.execute(
                                "DELETE FROM active_rules WHERE unit_id = ?",
                                (unit.target_unit_id,),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE active_rules
                                SET revoked_by_seq = COALESCE(revoked_by_seq, ?),
                                    revoked_at = COALESCE(revoked_at, ?)
                                WHERE unit_id = ?
                                """,
                                (unit.seq, unit.occurred_at, unit.target_unit_id),
                            )
                elif unit.unit_type in ("rule", "correction"):
                    revoked = conn.execute(
                        "SELECT 1 FROM revoked_units WHERE unit_id = ?",
                        (unit.unit_id,),
                    ).fetchone()
                    self._apply_claim_unit(conn, unit, entity_keys, revoked is not None)
                    if (
                        unit.unit_type == "correction"
                        and revoked is None
                        and unit.body_raw != REDACTED_MARKER
                    ):
                        self._index_observation_row(conn, unit, entity_keys)
                        self._supersede_matching_observations(conn, unit)
                else:
                    revoked = conn.execute(
                        "SELECT 1 FROM revoked_units WHERE unit_id = ?",
                        (unit.unit_id,),
                    ).fetchone()
                    if revoked is None and unit.body_raw != REDACTED_MARKER:
                        self._index_observation_row(conn, unit, entity_keys)
                        self._supersede_matching_observations(conn, unit)
                last_seq = unit.seq
                conn.execute(
                    """
                    INSERT OR REPLACE INTO projection_meta (key, value)
                    VALUES ('last_applied_seq', ?)
                    """,
                    (str(last_seq),),
                )
        return last_seq

    def consolidate(self, max_llm_tokens: int, max_wall_sec: float) -> dict[str, int]:
        _ = (max_llm_tokens, max_wall_sec)
        return {"processed": 0, "llm_tokens_used": 0, "elapsed_ms": 0}

    def _collect_p0_rules(
        self,
        conn: sqlite3.Connection,
        *,
        effective_ts: int,
        query_entities: tuple[str, ...],
        query_text: str,
    ) -> list[sqlite3.Row]:
        rows = conn.execute(
            """
            SELECT * FROM active_rules
            WHERE trust_tier = 'user_explicit'
              AND revoked_by_seq IS NULL
              AND occurred_at <= ?
              AND (valid_until IS NULL OR valid_until > ?)
              AND (superseded_at IS NULL OR superseded_at > ?)
            ORDER BY seq DESC
            """,
            (effective_ts, effective_ts, effective_ts),
        ).fetchall()
        hint_set = set(query_entities)
        q_tokens = {tok.strip(".,!?:;()[]{}\"'").lower() for tok in query_text.split()}
        q_tokens = {tok for tok in q_tokens if len(tok) >= 3 and tok not in STOP_WORDS}

        def rule_rank(row: sqlite3.Row) -> tuple[int, int, int]:
            row_entities = set(json.loads(cast(str, row["entity_keys_json"])))
            entity_hit = 1 if (hint_set and (row_entities & hint_set)) else 0
            text_lower = cast(str, row["body_raw"]).lower()
            token_hit = (
                1 if (q_tokens and any(tok in text_lower for tok in q_tokens)) else 0
            )
            global_bonus = 1 if not row_entities else 0
            return (
                -(entity_hit * 4 + token_hit * 2 + global_bonus),
                -int(row["seq"]),
                0,
            )

        return sorted(rows, key=rule_rank)

    def _collect_candidates(
        self,
        conn: sqlite3.Connection,
        *,
        req: QueryRequest,
        effective_ts: int,
        query_entities: tuple[str, ...],
    ) -> list[_ScoredCandidate]:
        fts_expr = sanitize_fts5_query(req.query_text)
        bm25_ranks: dict[int, int] = {}
        entity_ranks: dict[int, int] = {}
        vector_ranks: dict[int, int] = {}
        rows_by_seq: dict[int, sqlite3.Row] = {}

        if fts_expr is not None:
            fts_rows = conn.execute(
                """
                SELECT u.*, bm25(fts_units, 1.0, 2.0) AS bm25_score
                FROM fts_units
                JOIN indexed_units AS u ON u.seq = fts_units.rowid
                LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
                LEFT JOIN superseded_units AS s ON s.target_unit_id = u.unit_id
                WHERE fts_units MATCH ?
                  AND r.unit_id IS NULL
                  AND u.occurred_at <= ?
                  AND (u.valid_until IS NULL OR u.valid_until > ?)
                  AND (s.superseded_at IS NULL OR s.superseded_at > ?)
                ORDER BY bm25_score ASC
                LIMIT ?
                """,
                (
                    fts_expr,
                    effective_ts,
                    effective_ts,
                    effective_ts,
                    TOP_CANDIDATES_PER_CHANNEL,
                ),
            ).fetchall()
            for rank_idx, row in enumerate(fts_rows, start=1):
                seq = int(row["seq"])
                bm25_ranks[seq] = rank_idx
                rows_by_seq[seq] = row

        if query_entities:
            placeholders = ",".join("?" for _ in query_entities)
            ent_rows = conn.execute(
                f"""
                SELECT DISTINCT u.*
                FROM entity_mentions AS em
                JOIN indexed_units AS u ON u.seq = em.unit_seq
                LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
                LEFT JOIN superseded_units AS s ON s.target_unit_id = u.unit_id
                WHERE em.canonical_entity IN ({placeholders})
                  AND r.unit_id IS NULL
                  AND u.occurred_at <= ?
                  AND (u.valid_until IS NULL OR u.valid_until > ?)
                  AND (s.superseded_at IS NULL OR s.superseded_at > ?)
                ORDER BY u.occurred_at DESC, u.seq DESC
                LIMIT ?
                """,
                (
                    *query_entities,
                    effective_ts,
                    effective_ts,
                    effective_ts,
                    TOP_CANDIDATES_PER_CHANNEL,
                ),
            ).fetchall()
            for rank_idx, row in enumerate(ent_rows, start=1):
                seq = int(row["seq"])
                entity_ranks[seq] = rank_idx
                rows_by_seq.setdefault(seq, row)

        if self._embedding_mode != "off" and self._embedder is not None:
            query_vec = self._embedder.embed_one(req.query_text)
            vec_rows = conn.execute(
                """
                SELECT u.*, ue.vector_json
                FROM unit_embeddings AS ue
                JOIN indexed_units AS u ON u.seq = ue.unit_seq
                LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
                LEFT JOIN superseded_units AS s ON s.target_unit_id = u.unit_id
                WHERE r.unit_id IS NULL
                  AND u.occurred_at <= ?
                  AND (u.valid_until IS NULL OR u.valid_until > ?)
                  AND (s.superseded_at IS NULL OR s.superseded_at > ?)
                """,
                (effective_ts, effective_ts, effective_ts),
            ).fetchall()
            vec_scored: list[tuple[float, int, sqlite3.Row]] = []
            for row in vec_rows:
                raw_vec = cast(list[float], json.loads(cast(str, row["vector_json"])))
                sim = cosine_similarity(query_vec, raw_vec)
                if sim >= MIN_VECTOR_SIMILARITY:
                    vec_scored.append((sim, int(row["seq"]), row))
            vec_scored.sort(key=lambda item: (-item[0], -item[1]))
            for rank_idx, (_sim, seq, row) in enumerate(
                vec_scored[:TOP_CANDIDATES_PER_CHANNEL], start=1
            ):
                vector_ranks[seq] = rank_idx
                rows_by_seq.setdefault(seq, row)

        scored: list[_ScoredCandidate] = []
        for seq, row in rows_by_seq.items():
            tier = cast(TrustTier, row["trust_tier"])
            if not trust_tier_allowed(tier, req.min_trust_tier):
                continue
            rrf_score = 0.0
            if seq in bm25_ranks:
                rrf_score += 1.0 / (RRF_K + bm25_ranks[seq])
            if seq in entity_ranks:
                rrf_score += 1.2 / (RRF_K + entity_ranks[seq])
            if seq in vector_ranks:
                rrf_score += 0.9 / (RRF_K + vector_ranks[seq])
            age_ms = max(0, effective_ts - int(row["occurred_at"]))
            final_score = (
                rrf_score
                * TRUST_TIER_WEIGHT[tier]
                * _power_law_decay(age_ms)
                * _role_factor(cast(str, row["content_role"]))
            )
            scored.append(
                _ScoredCandidate(
                    unit_id=cast(str, row["unit_id"]),
                    seq=seq,
                    body_raw=cast(str, row["body_raw"]),
                    source_uri=cast(str, row["source_uri"]),
                    occurred_at=int(row["occurred_at"]),
                    trust_tier=tier,
                    supersedes_key=cast(str | None, row["supersedes_key"]),
                    score=round(final_score, 6),
                )
            )
        scored.sort(key=lambda item: (-item.score, -item.occurred_at, -item.seq))
        return scored

    def _collect_conflicts(
        self,
        conn: sqlite3.Connection,
        candidates: list[_ScoredCandidate],
        effective_ts: int,
    ) -> list[ContextItem]:
        def _iso_utc(ms: int) -> str:
            return datetime.fromtimestamp(ms / 1000.0, tz=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )

        conflicts: list[ContextItem] = []
        seen_pairs: set[tuple[str, str]] = set()
        for cand in candidates:
            older = conn.execute(
                """
                SELECT u.unit_id, u.source_uri, u.source_system, u.occurred_at, u.body_raw
                FROM superseded_units AS s
                JOIN indexed_units AS u ON u.unit_id = s.target_unit_id
                LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
                WHERE s.superseded_by_unit_id = ?
                  AND s.superseded_at <= ?
                  AND r.unit_id IS NULL
                ORDER BY u.seq DESC
                LIMIT 1
                """,
                (cand.unit_id, effective_ts),
            ).fetchone()
            if older is None:
                continue
            older_id = cast(str, older["unit_id"])
            pair_key = (cand.unit_id, older_id)
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            label = cand.supersedes_key or f"target:{older_id}"
            cand_ts = _iso_utc(cand.occurred_at)
            older_ts = _iso_utc(int(older["occurred_at"]))
            text = (
                f"[CONFLICT {label}] актуально ({cand_ts}, {cand.source_uri}): "
                f"{cand.body_raw[:600]}; заменено прежнее ({older_ts}, {older['source_uri']}): "
                f"{str(older['body_raw'])[:600]}"
            )
            conflicts.append(
                ContextItem(
                    priority="P3_CONFLICT",
                    text=text,
                    token_count=estimate_tokens(text),
                    unit_ids=(cand.unit_id, older_id),
                    source_uris=(cand.source_uri, cast(str, older["source_uri"])),
                    occurred_at=cand.occurred_at,
                    trust_tier=cand.trust_tier,
                    score=cand.score,
                )
            )
        return conflicts

    def query(self, req: QueryRequest) -> ContextPack:
        conn = self.require_conn()
        as_of_seq = self.last_applied_seq()
        effective_ts = (
            req.as_of_ts if req.as_of_ts is not None else (time.time_ns() // 1_000_000)
        )
        query_entities = extract_query_entities(req.query_text, req.entity_hints)
        rule_rows = self._collect_p0_rules(
            conn,
            effective_ts=effective_ts,
            query_entities=query_entities,
            query_text=req.query_text,
        )
        candidates = self._collect_candidates(
            conn,
            req=req,
            effective_ts=effective_ts,
            query_entities=query_entities,
        )
        conflict_items = (
            self._collect_conflicts(conn, candidates, effective_ts)
            if req.include_conflicts and self._preserve_conflict_pairs
            else []
        )

        budget = req.token_budget
        p0_cap = max(16, int(budget * SLOT_QUOTAS["P0_RULE"])) if rule_rows else 0
        conflict_reserve = (
            min(
                max(16, int(budget * SLOT_QUOTAS["P3_CONFLICT"])),
                sum(item.token_count for item in conflict_items),
            )
            if conflict_items
            else 0
        )

        packed: list[ContextItem] = []
        used_tokens = 0
        dropped = 0
        included_unit_ids: set[str] = set()

        def try_pack(
            *,
            priority: ContextPriority,
            text: str,
            unit_ids: tuple[str, ...],
            source_uris: tuple[str, ...],
            occurred_at: int,
            trust_tier: TrustTier,
            score: float,
            slot_cap: int,
        ) -> bool:
            nonlocal used_tokens
            tok = estimate_tokens(text)
            if tok <= slot_cap and used_tokens + tok <= budget:
                packed.append(
                    ContextItem(
                        priority=priority,
                        text=text,
                        token_count=tok,
                        unit_ids=unit_ids,
                        source_uris=source_uris,
                        occurred_at=occurred_at,
                        trust_tier=trust_tier,
                        score=score,
                    )
                )
                used_tokens += tok
                return True
            avail = min(slot_cap, budget - used_tokens)
            if avail >= MIN_CLIPPED_TOKENS:
                clipped = _clip_text_to_tokens(text, avail)
                if clipped:
                    clip_tok = estimate_tokens(clipped)
                    if clip_tok <= avail and used_tokens + clip_tok <= budget:
                        packed.append(
                            ContextItem(
                                priority=priority,
                                text=clipped,
                                token_count=clip_tok,
                                unit_ids=unit_ids,
                                source_uris=source_uris,
                                occurred_at=occurred_at,
                                trust_tier=trust_tier,
                                score=score,
                            )
                        )
                        used_tokens += clip_tok
                        return True
            return False

        p0_used = 0
        for row in rule_rows:
            if p0_used >= p0_cap:
                dropped += 1
                continue
            text = cast(str, row["body_raw"])
            if try_pack(
                priority="P0_RULE",
                text=text,
                unit_ids=(cast(str, row["unit_id"]),),
                source_uris=(cast(str, row["source_uri"]),),
                occurred_at=int(row["occurred_at"]),
                trust_tier="user_explicit",
                score=2.0,
                slot_cap=p0_cap - p0_used,
            ):
                p0_used += packed[-1].token_count
                included_unit_ids.add(cast(str, row["unit_id"]))
            else:
                dropped += 1

        # Unused P0 and all of P1_STATE flow down into P2_VERBATIM.
        if self._reranker is not None and candidates:
            by_id = {cand.unit_id: cand for cand in candidates}
            by_key: dict[str, list[_ScoredCandidate]] = {}
            for cand in candidates:
                if cand.supersedes_key:
                    by_key.setdefault(cand.supersedes_key, []).append(cand)
            scored_in = [
                ScoredMemoryCandidate(
                    unit_id=cand.unit_id,
                    text=cand.body_raw,
                    score=cand.score,
                    occurred_at=cand.occurred_at,
                    trust_tier=cand.trust_tier,
                    source_uri=cand.source_uri,
                    supersedes_key=cand.supersedes_key,
                )
                for cand in candidates
            ]
            reranked = self._reranker.rerank(req.query_text, scored_in)
            reordered: list[_ScoredCandidate] = []
            seen_ids: set[str] = set()
            for item in reranked:
                if item.unit_id not in by_id or item.unit_id in seen_ids:
                    continue
                chosen = by_id[item.unit_id]
                reordered.append(chosen)
                seen_ids.add(chosen.unit_id)
                if self._preserve_conflict_pairs and chosen.supersedes_key:
                    for sibling in by_key.get(chosen.supersedes_key, ()):
                        if sibling.unit_id not in seen_ids:
                            reordered.append(sibling)
                            seen_ids.add(sibling.unit_id)
            if not self._preserve_conflict_pairs:
                candidates = reordered
            else:
                reordered.extend(
                    cand for cand in candidates if cand.unit_id not in seen_ids
                )
                candidates = reordered
        p2_ceiling = budget - conflict_reserve
        for cand in candidates:
            if cand.unit_id in included_unit_ids:
                continue
            room = p2_ceiling - used_tokens
            if room <= 0:
                dropped += 1
                continue
            if try_pack(
                priority="P2_VERBATIM",
                text=cand.body_raw,
                unit_ids=(cand.unit_id,),
                source_uris=(cand.source_uri,),
                occurred_at=cand.occurred_at,
                trust_tier=cand.trust_tier,
                score=cand.score,
                slot_cap=room,
            ):
                included_unit_ids.add(cand.unit_id)
            else:
                dropped += 1

        for citem in conflict_items:
            room = budget - used_tokens
            if room <= 0:
                dropped += 1
                continue
            if not try_pack(
                priority="P3_CONFLICT",
                text=citem.text,
                unit_ids=citem.unit_ids,
                source_uris=citem.source_uris,
                occurred_at=citem.occurred_at,
                trust_tier=citem.trust_tier,
                score=citem.score,
                slot_cap=room,
            ):
                dropped += 1

        return ContextPack(
            engine_id=self.engine_id,
            as_of_seq=as_of_seq,
            token_budget=budget,
            tokens_used=used_tokens,
            items=tuple(packed),
            dropped_candidates=dropped,
            recall_tag=make_recall_tag(self.engine_id, as_of_seq),
        )

    def inspect_entity(self, canonical_entity_id: str) -> dict[str, object]:
        conn = self.require_conn()
        norm = canonical_entity_id.strip().lower()
        as_of_seq = self.last_applied_seq()
        rule_rows = conn.execute(
            """
            SELECT unit_id, unit_type, body_raw, source_uri, occurred_at, entity_keys_json
            FROM active_rules
            WHERE revoked_by_seq IS NULL AND superseded_by_seq IS NULL
            ORDER BY seq DESC
            """
        ).fetchall()
        active_rules: list[dict[str, object]] = []
        unit_ids: list[str] = []
        for row in rule_rows:
            keys = set(json.loads(cast(str, row["entity_keys_json"])))
            if norm in keys:
                uid = cast(str, row["unit_id"])
                unit_ids.append(uid)
                active_rules.append(
                    {
                        "unit_id": uid,
                        "unit_type": row["unit_type"],
                        "body_raw": row["body_raw"],
                        "source_uri": row["source_uri"],
                        "occurred_at": int(row["occurred_at"]),
                    }
                )

        obs_rows = conn.execute(
            """
            SELECT u.seq, u.unit_id, u.unit_type, u.occurred_at, u.valid_until,
                   u.trust_tier, u.source_system, u.source_uri, u.supersedes_key,
                   u.body_raw, s.superseded_by_unit_id
            FROM entity_mentions AS em
            JOIN indexed_units AS u ON u.seq = em.unit_seq
            LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
            LEFT JOIN superseded_units AS s ON s.target_unit_id = u.unit_id
            WHERE em.canonical_entity = ? AND r.unit_id IS NULL
            ORDER BY u.occurred_at DESC, u.seq DESC
            LIMIT ?
            """,
            (norm, MAX_ENTITY_INSPECT_LIMIT),
        ).fetchall()
        observations: list[dict[str, object]] = []
        for row in obs_rows:
            uid = cast(str, row["unit_id"])
            if uid not in unit_ids:
                unit_ids.append(uid)
            observations.append(
                {
                    "seq": int(row["seq"]),
                    "unit_id": uid,
                    "unit_type": row["unit_type"],
                    "occurred_at": int(row["occurred_at"]),
                    "valid_until": row["valid_until"],
                    "trust_tier": row["trust_tier"],
                    "source_system": row["source_system"],
                    "source_uri": row["source_uri"],
                    "supersedes_key": row["supersedes_key"],
                    "superseded_by_unit_id": row["superseded_by_unit_id"],
                    "body_raw": row["body_raw"],
                }
            )
        return {
            "canonical_entity_id": norm,
            "engine_id": self.engine_id,
            "as_of_seq": as_of_seq,
            "active_rules": active_rules,
            "observations": observations,
            "unit_ids": unit_ids,
        }

    @staticmethod
    def _derive_rule_source_system(source_uri: str) -> str:
        lower = source_uri.lower()
        if lower.startswith("company-context://"):
            return "company_context"
        if lower.startswith("ui://"):
            return "user_ui"
        return "rule"

    @staticmethod
    def _record_matches_scope(
        *,
        source_system: str,
        source_uri: str,
        entity_refs: Sequence[dict[str, str]],
        scope_norm: str,
    ) -> bool:
        if source_system.strip().lower() == scope_norm:
            return True
        if source_uri.strip().lower().startswith(f"{scope_norm}://"):
            return True
        for ref in entity_refs:
            etype = ref.get("type", "").strip().lower()
            if etype in ("project", "repo", "space"):
                eid = ref.get("id", "").strip().lower()
                if eid == scope_norm or f"{etype}:{eid}" == scope_norm:
                    return True
        return False

    @staticmethod
    def _record_matches_entity(
        entity_refs: Sequence[dict[str, str]], entity_norm: str
    ) -> bool:
        for ref in entity_refs:
            if canonical_entity_key(ref) == entity_norm:
                return True
            if ref.get("id", "").strip().lower() == entity_norm:
                return True
            if ref.get("raw", "").strip().lower() == entity_norm:
                return True
        return False

    def list_records(
        self,
        *,
        query: str | None = None,
        scope: str | None = None,
        kind: str | None = None,
        entity: str | None = None,
        before_seq: int | None = None,
        limit: int = 20,
    ) -> JsonObject:
        conn = self.require_conn()
        as_of_seq = self.last_applied_seq()
        scope_norm = scope.strip().lower() if scope else None
        entity_norm = entity.strip().lower() if entity else None
        query_norm = query.strip().lower() if query else None

        fts_seqs: set[int] | None = None
        if query is not None:
            fts_expr = sanitize_fts5_query(query)
            if fts_expr is not None:
                fts_seqs = {
                    int(row["rowid"])
                    for row in conn.execute(
                        "SELECT rowid FROM fts_units WHERE fts_units MATCH ?",
                        (fts_expr,),
                    ).fetchall()
                }
            else:
                fts_seqs = set()

        by_unit_id: dict[str, JsonObject] = {}

        if kind in (None, "rule", "correction"):
            rule_rows = conn.execute(
                """
                SELECT seq, unit_id, unit_type, occurred_at, valid_until,
                       trust_tier, source_uri, entity_keys_json, body_raw
                FROM active_rules
                WHERE trust_tier = 'user_explicit'
                  AND revoked_by_seq IS NULL
                  AND superseded_by_seq IS NULL
                  AND body_raw != ?
                ORDER BY seq DESC
                """,
                (REDACTED_MARKER,),
            ).fetchall()
            for row in rule_rows:
                seq = int(row["seq"])
                if before_seq is not None and seq >= before_seq:
                    continue
                utype = cast(str, row["unit_type"])
                if kind is not None and utype != kind:
                    continue
                keys = cast("list[str]", json.loads(cast(str, row["entity_keys_json"])))
                refs: list[dict[str, str]] = []
                for key in keys:
                    if ":" in key:
                        etype, eid = key.split(":", 1)
                        refs.append({"type": etype, "id": eid, "raw": key})
                src_uri = cast(str, row["source_uri"])
                src_sys = self._derive_rule_source_system(src_uri)
                body_raw = cast(str, row["body_raw"])
                if scope_norm is not None and not self._record_matches_scope(
                    source_system=src_sys,
                    source_uri=src_uri,
                    entity_refs=refs,
                    scope_norm=scope_norm,
                ):
                    continue
                if entity_norm is not None and not self._record_matches_entity(
                    refs, entity_norm
                ):
                    continue
                if query_norm is not None:
                    haystack = f"{body_raw} {src_uri} {' '.join(keys)}".lower()
                    if query_norm not in haystack:
                        continue
                uid = cast(str, row["unit_id"])
                by_unit_id[uid] = {
                    "seq": seq,
                    "unit_id": uid,
                    "unit_type": utype,
                    "priority": "P0_RULE",
                    "occurred_at": int(row["occurred_at"]),
                    "valid_until": row["valid_until"],
                    "trust_tier": cast(str, row["trust_tier"]),
                    "source_system": src_sys,
                    "source_uri": src_uri,
                    "entity_refs": cast(list[object], refs),
                    "body_raw": body_raw,
                }

        if kind in (None, "observation", "correction"):
            obs_rows = conn.execute(
                """
                SELECT u.seq, u.unit_id, u.unit_type, u.occurred_at, u.valid_until,
                       u.trust_tier, u.source_system, u.source_uri,
                       u.entity_refs_json, u.entities_text, u.body_raw
                FROM indexed_units AS u
                LEFT JOIN revoked_units AS r ON r.unit_id = u.unit_id
                LEFT JOIN superseded_units AS s ON s.target_unit_id = u.unit_id
                WHERE r.unit_id IS NULL
                  AND s.target_unit_id IS NULL
                  AND u.body_raw != ?
                ORDER BY u.seq DESC
                """,
                (REDACTED_MARKER,),
            ).fetchall()
            for row in obs_rows:
                seq = int(row["seq"])
                if before_seq is not None and seq >= before_seq:
                    continue
                utype = cast(str, row["unit_type"])
                if kind is not None and utype != kind:
                    continue
                uid = cast(str, row["unit_id"])
                if uid in by_unit_id:
                    continue
                refs = cast(
                    "list[dict[str, str]]",
                    json.loads(cast(str, row["entity_refs_json"])),
                )
                src_sys = cast(str, row["source_system"])
                src_uri = cast(str, row["source_uri"])
                body_raw = cast(str, row["body_raw"])
                entities_text = cast(str, row["entities_text"])
                if scope_norm is not None and not self._record_matches_scope(
                    source_system=src_sys,
                    source_uri=src_uri,
                    entity_refs=refs,
                    scope_norm=scope_norm,
                ):
                    continue
                if entity_norm is not None and not self._record_matches_entity(
                    refs, entity_norm
                ):
                    continue
                if query_norm is not None:
                    fts_hit = fts_seqs is not None and seq in fts_seqs
                    sub_hit = (
                        query_norm in body_raw.lower()
                        or query_norm in src_uri.lower()
                        or query_norm in entities_text.lower()
                    )
                    if not fts_hit and not sub_hit:
                        continue
                by_unit_id[uid] = {
                    "seq": seq,
                    "unit_id": uid,
                    "unit_type": utype,
                    "priority": "P2_VERBATIM",
                    "occurred_at": int(row["occurred_at"]),
                    "valid_until": row["valid_until"],
                    "trust_tier": cast(str, row["trust_tier"]),
                    "source_system": src_sys,
                    "source_uri": src_uri,
                    "entity_refs": cast(list[object], refs),
                    "body_raw": body_raw,
                }

        ordered = sorted(
            by_unit_id.values(),
            key=lambda item: int(cast(int, item["seq"])),
            reverse=True,
        )
        has_more = len(ordered) > limit
        page = ordered[:limit]
        next_before = int(cast(int, page[-1]["seq"])) if page else before_seq
        return {
            "engine_id": self.engine_id,
            "as_of_seq": as_of_seq,
            "items": cast(list[object], page),
            "next_before_seq": next_before,
            "has_more": has_more,
        }

    def status(self) -> JsonObject:
        conn = self.require_conn()
        indexed = int(conn.execute("SELECT COUNT(*) FROM indexed_units").fetchone()[0])
        rules = int(
            conn.execute(
                "SELECT COUNT(*) FROM active_rules WHERE revoked_by_seq IS NULL AND superseded_by_seq IS NULL"
            ).fetchone()[0]
        )
        revoked = int(conn.execute("SELECT COUNT(*) FROM revoked_units").fetchone()[0])
        return {
            "engine_id": self.engine_id,
            "schema_version": self.schema_version,
            "config_hash": self._config_hash,
            "last_applied_seq": self.last_applied_seq(),
            "indexed_units": indexed,
            "active_rules": rules,
            "revoked_units": revoked,
        }
