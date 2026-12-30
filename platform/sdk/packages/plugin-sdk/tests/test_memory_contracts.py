"""Unit tests for canonical MemoryLedger -> MemoryEngine SDK contracts and SQLite PRAGMAs."""

from __future__ import annotations

from pathlib import Path

import pytest
from serafima_plugin_api import ConfigError

from serafima_plugin_sdk.contracts.memory import (
    DEFAULT_TOKEN_BUDGET,
    MEMORY_RECALL_TAG_PREFIX,
    ContextItem,
    ContextPack,
    MemoryEngine,
    MemoryUnit,
    QueryRequest,
    canonical_entity_key,
    estimate_tokens,
    generate_uuidv7,
    make_recall_tag,
    trust_tier_allowed,
    validate_context_pack_output,
    validate_memory_append_input,
    validate_memory_query_input,
    validate_memory_read_batch_output,
)
from serafima_plugin_sdk.sqlite_store import open_memory_sqlite


def test_open_memory_sqlite_enforces_arm64_and_security_pragmas(
    tmp_path: Path,
) -> None:
    conn = open_memory_sqlite(tmp_path / "mem.sqlite3")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA cache_size").fetchone()[0] == -32000
        assert conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 2000
        assert conn.execute("PRAGMA mmap_size").fetchone()[0] >= 0
    finally:
        conn.close()


def test_uuidv7_ordering_and_version_bits() -> None:
    u1 = generate_uuidv7(1_700_000_000_000)
    u2 = generate_uuidv7(1_700_000_000_050)
    assert len(u1) == 36
    assert u1[14] == "7"
    assert u1[19] in {"8", "9", "a", "b"}
    assert u1 < u2


def test_memory_unit_and_query_roundtrip() -> None:
    unit = MemoryUnit(
        seq=1,
        unit_id=generate_uuidv7(1_700_000_000_000),
        unit_type="observation",
        occurred_at=1_700_000_000_000,
        observed_at=1_700_000_000_100,
        valid_until=None,
        trust_tier="system_of_record",
        content_role="artifact",
        source_system="git",
        source_uri="https://git.example/org/app/-/merge_requests/10",
        external_id="mr:10",
        author_id="dev1",
        idempotency_key="k" * 64,
        content_hash="h" * 64,
        target_unit_id=None,
        supersedes_key=None,
        entity_refs=({"type": "issue", "id": "TICK-802", "raw": "TICK-802"},),
        provenance={"repo": "org/app"},
        body_raw="Fix TICK-802 retry storm with redis lock",
    )
    decoded = MemoryUnit.from_json(unit.to_json())
    assert decoded == unit
    assert canonical_entity_key(decoded.entity_refs[0]) == "issue:tick-802"
    assert trust_tier_allowed("user_explicit", "team_peer") is True
    assert trust_tier_allowed("untrusted_ext", "team_peer") is False

    req = QueryRequest(
        query_text="TICK-802 redis lock",
        entity_hints=("issue:TICK-802",),
    )
    assert req.token_budget == DEFAULT_TOKEN_BUDGET
    assert QueryRequest.from_json(req.to_json()) == req

    tag = make_recall_tag("engine_a_fts5_v1", 1)
    assert tag.startswith(MEMORY_RECALL_TAG_PREFIX)
    text = "Проверка mixed Russian and English C++ tokens"
    tok = estimate_tokens(text)
    assert tok > 0
    pack = ContextPack(
        engine_id="engine_a_fts5_v1",
        as_of_seq=1,
        token_budget=DEFAULT_TOKEN_BUDGET,
        tokens_used=tok,
        items=(
            ContextItem(
                priority="P2_VERBATIM",
                text=text,
                token_count=tok,
                unit_ids=(unit.unit_id,),
                source_uris=(unit.source_uri,),
                occurred_at=unit.occurred_at,
                trust_tier="system_of_record",
                score=0.95,
            ),
        ),
        dropped_candidates=0,
        recall_tag=tag,
    )
    validate_context_pack_output(pack.to_json())


def test_contract_validation_rejects_invalid_inputs_and_budgets() -> None:
    with pytest.raises(ConfigError):
        validate_memory_append_input(
            {
                "unit_type": "tombstone",
                "trust_tier": "user_explicit",
                "content_role": "human_user",
                "source_system": "user_ui",
                "source_uri": "ui://memory",
                "external_id": "t-1",
                "body_raw": "revoke",
            }
        )

    with pytest.raises(ConfigError):
        validate_memory_query_input({"query_text": "test", "token_budget": 10})

    with pytest.raises(ConfigError):
        validate_context_pack_output(
            {
                "engine_id": "engine_a_fts5_v1",
                "as_of_seq": 1,
                "token_budget": 100,
                "tokens_used": 120,
                "items": [
                    {
                        "priority": "P0_RULE",
                        "text": "rule",
                        "token_count": 120,
                        "unit_ids": ["u1"],
                        "source_uris": ["ui://1"],
                        "occurred_at": 1,
                        "trust_tier": "user_explicit",
                        "score": 1.0,
                    }
                ],
                "dropped_candidates": 0,
                "recall_tag": "serafima:recall:engine_a_fts5_v1:seq=1",
            }
        )

    with pytest.raises(ConfigError):
        validate_memory_read_batch_output(
            {
                "units": [],
                "next_after_seq": -1,
                "has_more": False,
                "head_seq": 0,
            }
        )


def test_memory_engine_protocol_is_runtime_checkable() -> None:
    class _DummyEngine:
        engine_id = "dummy"
        schema_version = 1

        def reset_projection(self) -> None:
            return None

        def apply_batch(self, units, mode):
            return 0

        def consolidate(self, max_llm_tokens: int, max_wall_sec: float):
            return {"processed": 0}

        def query(self, req: QueryRequest) -> ContextPack:
            return ContextPack(
                engine_id="dummy",
                as_of_seq=0,
                token_budget=req.token_budget,
                tokens_used=0,
                items=(),
                dropped_candidates=0,
                recall_tag=make_recall_tag("dummy", 0),
            )

        def inspect_entity(self, canonical_entity_id: str):
            return {"entity_id": canonical_entity_id}

    assert isinstance(_DummyEngine(), MemoryEngine)


def test_extract_entity_tuples_roundtrip_and_filtering() -> None:
    from serafima_plugin_sdk.contracts.memory import extract_entity_tuples

    assert ("mr", "core/billing!42", "mr:core/billing!42") in extract_entity_tuples(
        "Check mr:core/billing!42."
    )
    assert ("pr", "org/repo#12", "pr:org/repo#12") in extract_entity_tuples(
        "See pr:org/repo#12,"
    )
    assert ("service", "billing", "service:billing") in extract_entity_tuples(
        "Fix service:billing."
    )
    issues = [
        eid
        for etype, eid, _ in extract_entity_tuples("UTF-8 SHA-256 ISO-8601 APP-101")
        if etype == "issue"
    ]
    assert issues == ["APP-101"]
