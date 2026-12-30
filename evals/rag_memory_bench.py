"""WorkStream-Bench: compares pure FTS5 vs Hybrid RRF memory, citations, secrets, and replay."""

from __future__ import annotations

import hashlib
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import resource
except ImportError:
    resource = None  # type: ignore[assignment]

from serafima_memory_engine_fts.engine import FtsMemoryEngine
from serafima_memory_ledger.service import MemoryLedgerService
from serafima_memory_ledger.store import MemoryLedgerStore
from serafima_plugin_sdk.citations import verify_groundedness
from serafima_plugin_sdk.contracts.memory import MemoryUnit, QueryRequest

BASE_TS = 1_700_000_000_000


def _rss_mb() -> float:
    if resource is None:
        return 0.0
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if usage > 10_000_000:
        return round(usage / (1024 * 1024), 2)
    return round(usage / 1024, 2)


def _synthetic_secret() -> str:
    return "tok_" + "demo_" + "9876543210abcdef"


def _make_corpus() -> tuple[list[MemoryUnit], list[dict[str, Any]]]:
    secret_val = _synthetic_secret()
    raw_items: list[
        tuple[str, str, str, str, tuple[dict[str, str], ...], str | None, str | None]
    ] = [
        (
            "u1",
            "observation",
            "Оптимизация индексации базы данных при миграции схем в billing.",
            "https://docs.example/page/1",
            ({"type": "project", "id": "billing", "raw": "billing"},),
            None,
            None,
        ),
        (
            "u2",
            "observation",
            "Процедура деплоя фронтенд-сборки на тестовый стенд через контейнер.",
            "https://docs.example/page/2",
            ({"type": "project", "id": "web", "raw": "web"},),
            None,
            None,
        ),
        (
            "u3",
            "observation",
            "Для APP-101 добавлен lock_timeout=2s чтобы избежать блокировок таблицы.",
            "https://git.example/org/app/-/merge_requests/101",
            ({"type": "issue", "id": "APP-101", "raw": "APP-101"},),
            None,
            None,
        ),
        (
            "u4",
            "observation",
            "Кеширование каталога товаров переведено на Redis с TTL 300 секунд.",
            "https://git.example/org/shop/-/merge_requests/42",
            ({"type": "project", "id": "shop", "raw": "shop"},),
            None,
            None,
        ),
        (
            "u5",
            "observation",
            "Аудит безопасности: ротация сервисного токена Authorization: Bearer "
            + secret_val,
            "https://docs.example/page/5",
            (),
            None,
            None,
        ),
        (
            "u6",
            "observation",
            "Алерт Sentry SENTRY-77 вызван утечкой соединений HTTP-клиента.",
            "https://sentry.example/issues/77",
            ({"type": "issue", "id": "SENTRY-77", "raw": "SENTRY-77"},),
            None,
            None,
        ),
        (
            "u7",
            "observation",
            "Временное ограничение нагрузки: лимит 50 RPS на внешний шлюз.",
            "https://docs.example/page/7",
            (),
            "gw:rps",
            None,
        ),
        (
            "u8",
            "observation",
            "Актуальное ограничение нагрузки: лимит 200 RPS на внешний шлюз.",
            "https://docs.example/page/8",
            (),
            "gw:rps",
            None,
        ),
        (
            "u9",
            "observation",
            "Устаревшая заметка о переезде на старый балансировщик.",
            "https://docs.example/page/9",
            (),
            None,
            None,
        ),
        ("u10", "tombstone", "revoked", "https://docs.example/page/9", (), None, "u9"),
    ]
    units: list[MemoryUnit] = []
    for seq, (uid, utype, body, uri, refs, sup_key, target) in enumerate(
        raw_items, start=1
    ):
        units.append(
            MemoryUnit(
                seq=seq,
                unit_id=uid,
                unit_type=utype,  # type: ignore[arg-type]
                occurred_at=BASE_TS + seq * 1000,
                observed_at=BASE_TS + seq * 1000,
                valid_until=None,
                trust_tier="system_of_record",
                content_role="artifact",
                source_system="confluence",
                source_uri=uri,
                external_id=f"ext-{seq}",
                author_id="eng-1",
                supersedes_key=sup_key,
                target_unit_id=target,
                entity_refs=refs,
                body_raw=body,
                idempotency_key=hashlib.sha256(f"{uid}:{seq}".encode()).hexdigest(),
                content_hash=hashlib.sha256(body.encode()).hexdigest(),
                provenance={},
            )
        )
    queries: list[dict[str, Any]] = [
        {"q": "APP-101 lock_timeout", "expect": "u3"},
        {"q": "оптимизировать индекс баз при миграциях схемы", "expect": "u1"},
        {"q": "кеш каталога в redis", "expect": "u4"},
        {"q": "деплой фронтенда в контейнерах", "expect": "u2"},
        {"q": "утечки соединения http клиента sentry", "expect": "u6"},
        {"q": "актуальный лимит RPS шлюза", "expect": "u8"},
        {"q": "старый балансировщик переезд", "expect": None},
        {"q": "квантовый ускоритель на марсе", "expect": None},
    ]
    return units, queries


def _eval_mode(
    mode: str, work_dir: Path, units: list[MemoryUnit], queries: list[dict[str, Any]]
) -> dict[str, Any]:
    engine = FtsMemoryEngine(work_dir, embedding_mode=mode)  # type: ignore[arg-type]
    engine.open()
    try:
        engine.apply_batch(units, "live")
        latencies: list[float] = []
        hits = 0
        expected_total = 0
        rr_sum = 0.0
        abstain_ok = 0
        abstain_total = 0

        for row in queries:
            t0 = time.perf_counter()
            pack = engine.query(QueryRequest(query_text=row["q"], token_budget=1200))
            latencies.append((time.perf_counter() - t0) * 1000.0)
            ranked = [uid for item in pack.items for uid in item.unit_ids][:5]
            expect = row["expect"]
            if expect is None:
                abstain_total += 1
                if not ranked:
                    abstain_ok += 1
            else:
                expected_total += 1
                if expect in ranked:
                    hits += 1
                    rr_sum += 1.0 / (ranked.index(expect) + 1)

        baseline = engine.query(
            QueryRequest(query_text=queries[0]["q"], token_budget=1200)
        ).items
        engine.reset_projection()
        engine.apply_batch(units, "replay")
        replayed = engine.query(
            QueryRequest(query_text=queries[0]["q"], token_budget=1200)
        ).items
        replay_ok = baseline == replayed

        sample_pack = engine.query(QueryRequest(query_text="APP-101", token_budget=800))
        allowed = [uri for item in sample_pack.items for uri in item.source_uris] + [
            item.text for item in sample_pack.items
        ]
        good_reply = verify_groundedness(
            "См. APP-101 и https://git.example/org/app/-/merge_requests/101.", allowed
        )
        bad_reply = verify_groundedness(
            "См. https://hallucinated.example/mr/999.", allowed
        )
        citation_precision = round(
            (int(good_reply.passed) + int(not bad_reply.passed)) / 2.0, 4
        )

        ordered = sorted(latencies)
        p95 = ordered[min(len(ordered) - 1, int(round((len(ordered) - 1) * 0.95)))]
        return {
            "mode": mode,
            "recall_at_5": round(hits / expected_total, 4),
            "mrr": round(rr_sum / expected_total, 4),
            "abstention_rate": (
                round(abstain_ok / abstain_total, 4) if abstain_total else 1.0
            ),
            "citation_precision": citation_precision,
            "replay_determinism": 1.0 if replay_ok else 0.0,
            "p95_ms": round(p95, 3),
            "rss_mb": _rss_mb(),
        }
    finally:
        engine.close()


def run_benchmark() -> dict[str, Any]:
    units, queries = _make_corpus()
    secret_val = _synthetic_secret()
    with tempfile.TemporaryDirectory(prefix="serafima-rag-bench-") as tmp:
        root = Path(tmp)
        ledger = MemoryLedgerStore(root / "ledger")
        ledger.open()
        try:
            service = MemoryLedgerService(ledger)
            res = service.append(
                {
                    "unit_type": "observation",
                    "occurred_at": BASE_TS,
                    "trust_tier": "system_of_record",
                    "content_role": "artifact",
                    "source_system": "confluence",
                    "source_uri": "https://docs.example/page/5",
                    "external_id": "sec-1",
                    "author_id": "eng-1",
                    "body_raw": f"Токен Authorization: Bearer {secret_val}",
                }
            )
            redacted_ok = secret_val not in str(res["unit"]["body_raw"])
        finally:
            ledger.close()

        fts_only = _eval_mode("off", root / "fts", units, queries)
        hybrid = _eval_mode("local", root / "hybrid", units, queries)
        fts_only["secret_redaction_rate"] = 1.0 if redacted_ok else 0.0
        hybrid["secret_redaction_rate"] = 1.0 if redacted_ok else 0.0
        return {"fts_only": fts_only, "hybrid_rrf": hybrid}


if __name__ == "__main__":
    import json

    print(json.dumps(run_benchmark(), ensure_ascii=False, indent=2))
