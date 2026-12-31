"""Regression tests for conflict pair preservation, ISO timestamps, and out-of-order supersede."""

from __future__ import annotations

from pathlib import Path

from serafima_memory_engine_fts.engine import FtsMemoryEngine
from serafima_plugin_sdk.contracts.memory import (
    MemoryUnit,
    QueryRequest,
    ScoredMemoryCandidate,
)


def _unit(
    seq: int,
    unit_id: str,
    body: str,
    occurred_at: int,
    *,
    supersedes_key: str | None = "decision:cache",
    target_unit_id: str | None = None,
) -> MemoryUnit:
    return MemoryUnit.from_json(
        {
            "seq": seq,
            "unit_id": unit_id,
            "unit_type": "correction" if target_unit_id else "observation",
            "occurred_at": occurred_at,
            "observed_at": occurred_at,
            "valid_until": None,
            "trust_tier": "system_of_record",
            "content_role": "artifact",
            "source_system": "git",
            "source_uri": f"https://git.example/org/repo/-/issues/{seq}",
            "external_id": f"ext-{seq}",
            "author_id": "eng",
            "idempotency_key": f"idem-{seq}",
            "content_hash": f"{seq:064x}",
            "target_unit_id": target_unit_id,
            "supersedes_key": supersedes_key,
            "entity_refs": [],
            "provenance": {},
            "body_raw": body,
        }
    )


class _TopOneReranker:
    def rerank(
        self,
        query: str,
        candidates: list[ScoredMemoryCandidate],
        *,
        top_k: int | None = None,
    ) -> list[ScoredMemoryCandidate]:
        return candidates[:1]


def test_conflict_pair_includes_iso_timestamps_and_target_only_corrections(
    tmp_path: Path,
) -> None:
    engine = FtsMemoryEngine(tmp_path / "mem", embedding_mode="off")
    engine.open()
    try:
        t1 = 1_700_000_000_000
        t2 = 1_700_100_000_000
        # Target-unit-id correction without supersedes_key.
        u1 = _unit(1, "u1", "billing service uses memcached", t1, supersedes_key=None)
        u2 = _unit(
            2,
            "u2",
            "billing service switched to dragonfly",
            t2,
            supersedes_key=None,
            target_unit_id="u1",
        )
        engine.apply_batch([u1, u2], "live")
        pack = engine.query(
            QueryRequest(query_text="billing service cache", token_budget=2400)
        )
        conflicts = [item for item in pack.items if item.priority == "P3_CONFLICT"]
        assert len(conflicts) == 1
        assert "2023-11-14T22:13:20Z" in conflicts[0].text
        assert "2023-11-16T02:00:00Z" in conflicts[0].text
        assert "dragonfly" in conflicts[0].text
        assert "memcached" in conflicts[0].text
    finally:
        engine.close()


def test_out_of_order_ingest_and_top1_reranker_guard(tmp_path: Path) -> None:
    t_old = 1_700_000_000_000
    t_new = 1_700_200_000_000
    u_new = _unit(1, "u-new", "checkout retries set to 3", t_new)
    u_old = _unit(2, "u-old", "checkout retries set to 10", t_old)

    eng_guard = FtsMemoryEngine(
        tmp_path / "guard",
        embedding_mode="off",
        reranker=_TopOneReranker(),
        preserve_conflict_pairs=True,
    )
    eng_guard.open()
    try:
        eng_guard.apply_batch([u_new, u_old], "live")
        pack = eng_guard.query(
            QueryRequest(query_text="checkout retries", token_budget=2400)
        )
        conflicts = [item for item in pack.items if item.priority == "P3_CONFLICT"]
        assert len(conflicts) == 1
        assert "retries set to 3" in conflicts[0].text
        assert "retries set to 10" in conflicts[0].text
    finally:
        eng_guard.close()
