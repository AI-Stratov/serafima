from __future__ import annotations

from pathlib import Path

from serafima_plugin_sdk.contracts.memory import MemoryUnit, QueryRequest

from serafima_memory_engine_fts.engine import FtsMemoryEngine


def _unit(
    seq: int,
    unit_id: str,
    body: str,
    *,
    unit_type: str = "observation",
    target: str | None = None,
) -> MemoryUnit:
    return MemoryUnit(
        seq=seq,
        unit_id=unit_id,
        unit_type=unit_type,  # type: ignore[arg-type]
        occurred_at=1_700_000_000_000 + seq * 1000,
        observed_at=1_700_000_000_000 + seq * 1000,
        valid_until=None,
        trust_tier="system_of_record",
        content_role="artifact",
        source_system="confluence",
        source_uri=f"https://docs.example/page/{seq}",
        external_id=f"doc-{seq}",
        author_id="u1",
        supersedes_key=None,
        target_unit_id=target,
        entity_refs=(),
        body_raw=body,
        idempotency_key=f"ik-{seq}",
        content_hash="a" * 64,
        provenance={},
    )


def test_hybrid_rrf_retrieves_morphological_ru_match_missed_by_fts(
    tmp_path: Path,
) -> None:
    units = [
        _unit(1, "u1", "Оптимизация индексации базы данных при миграции схем."),
        _unit(2, "u2", "Процедура деплоя фронтенд-сборки на тестовый стенд."),
        _unit(3, "u3", "Планирование квартального бюджета команды разработки."),
    ]
    fts_only = FtsMemoryEngine(tmp_path / "fts", embedding_mode="off")
    hybrid = FtsMemoryEngine(tmp_path / "hybrid", embedding_mode="local")
    fts_only.open()
    hybrid.open()
    try:
        fts_only.apply_batch(units, "live")
        hybrid.apply_batch(units, "live")
        # Morphological inflection differs from exact token in FTS5 unicode61.
        req = QueryRequest(
            query_text="оптимизировать индекс баз при миграциях схемы",
            token_budget=800,
        )
        pack_fts = fts_only.query(req)
        pack_hyb = hybrid.query(req)
        assert pack_hyb.items, "Hybrid RRF must retrieve morphologically related unit"
        assert "u1" in pack_hyb.items[0].unit_ids
        assert len(pack_hyb.items) >= len(pack_fts.items)

        # Tombstone removes unit from both FTS5 and vector channels.
        tomb = _unit(4, "u4", "revoked", unit_type="tombstone", target="u1")
        hybrid.apply_batch([tomb], "live")
        after_revoke = hybrid.query(req)
        assert all("u1" not in item.unit_ids for item in after_revoke.items)

        # Replay produces identical output.
        hybrid.reset_projection()
        hybrid.apply_batch([*units, tomb], "replay")
        replayed = hybrid.query(req)
        assert replayed.items == after_revoke.items
    finally:
        fts_only.close()
        hybrid.close()


def test_stopwords_prevent_false_abstention_while_preserving_tech_acronyms(
    tmp_path: Path,
) -> None:
    import pytest

    from serafima_memory_engine_fts.query_parser import sanitize_fts5_query

    assert sanitize_fts5_query("квантовый ускоритель на марсе") == (
        '"квантовый" OR "ускоритель" OR "марсе"'
    )
    assert sanitize_fts5_query("на в и с") is None
    assert sanitize_fts5_query("go db mr ci") == '"go" OR "db" OR "mr" OR "ci"'

    with pytest.raises(NotImplementedError, match="не поддерживается"):
        FtsMemoryEngine(tmp_path / "remote", embedding_mode="remote")


def test_p0_rule_ranking_ignores_stopwords(tmp_path: Path) -> None:
    engine = FtsMemoryEngine(tmp_path / "rules", embedding_mode="local")
    engine.open()
    try:
        r_older = _unit(
            1,
            "r1",
            "Правило для деплоя сервисов и как писать отчёты.",
            unit_type="rule",
        )
        r_newer = _unit(
            2,
            "r2",
            "Всегда проверять миграции перед релизом.",
            unit_type="rule",
        )
        r_older = MemoryUnit(**{**r_older.__dict__, "trust_tier": "user_explicit"})
        r_newer = MemoryUnit(**{**r_newer.__dict__, "trust_tier": "user_explicit"})
        engine.apply_batch([r_older, r_newer], "live")

        conn = engine.require_conn()
        ranked = engine._collect_p0_rules(
            conn,
            effective_ts=1_700_000_010_000,
            query_entities=(),
            query_text="для как the несуществующееслово",
        )
        assert [row["unit_id"] for row in ranked] == ["r2", "r1"]
    finally:
        engine.close()
