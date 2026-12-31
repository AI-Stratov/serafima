from __future__ import annotations

import json
from pathlib import Path

from domain.runtime.invocation import CallRecord
from infrastructure.runtime.observability import (
    export_jsonl,
    export_otlp_json,
    summarize_metrics,
)
from infrastructure.runtime.trace import TraceStore


def test_trace_redacts_secrets_keeps_model_metrics_and_exports_jsonl_otlp(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "trace.sqlite3"
    times = iter(
        [
            "2026-12-30T10:00:00+00:00",
            "2026-12-30T10:00:00.100000+00:00",
            "2026-12-30T10:00:00.250000+00:00",
            "2026-12-30T10:00:00.300000+00:00",
            "2026-12-30T10:00:00.500000+00:00",
        ]
    )
    store = TraceStore.open_writer(
        db_path,
        now=lambda: next(times, "2026-12-30T10:00:01+00:00"),
        store_payloads=False,
    )
    try:
        store.begin_epoch(
            "ep-1",
            python_version="3.13",
            host_version="0.1.1",
            api_version="0.1.1",
            sdk_version="0.1.7",
            code_digests="{}",
            profile="{}",
        )
        store.start_call(
            CallRecord(
                call_id="c1",
                run_id="r1",
                parent_call_id=None,
                epoch="ep-1",
                caller_instance=None,
                provider_instance="model",
                contract="model.complete.v0",
                input='{"secret_prompt":"TOP_SECRET"}',
                started_at="2026-12-30T10:00:00.100000+00:00",
            ),
            event_payload="started",
        )
        store.emit_event(
            "ep-1",
            "model",
            "c1",
            "model.response",
            json.dumps(
                {
                    "status": 200,
                    "requested_alias": "local-model",
                    "usage": {
                        "prompt_tokens": 120,
                        "completion_tokens": 30,
                        "total_tokens": 150,
                    },
                    "total_ms": 150.0,
                    "wire_body": {"messages": [{"content": "TOP_SECRET"}]},
                }
            ),
        )
        store.finish_call(
            "c1",
            "completed",
            "done",
            result='{"text":"SECRET_OUTPUT"}',
            epoch="ep-1",
            provider_instance="model",
        )
        metrics = summarize_metrics(store, epoch="ep-1")
        assert metrics["total_calls"] == 1
        assert metrics["tokens"] == {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "cached_prompt_tokens": 0,
            "reasoning_tokens": 0,
        }

        jsonl_path = tmp_path / "trace.jsonl"
        otlp_path = tmp_path / "trace.otlp.json"
        written = export_jsonl(store, jsonl_path, epoch="ep-1")
        assert written >= 3
        jsonl_text = jsonl_path.read_text(encoding="utf-8")
        assert "TOP_SECRET" not in jsonl_text
        assert "SECRET_OUTPUT" not in jsonl_text
        assert "150" in jsonl_text

        otlp = export_otlp_json(store, otlp_path, epoch="ep-1")
        spans = otlp["resourceSpans"][0]["scopeSpans"][0]["spans"]  # type: ignore[index]
        assert len(spans) == 1
        attr_keys = {a["key"] for a in spans[0]["attributes"]}
        assert "gen_ai.usage.total_tokens" in attr_keys
    finally:
        store.close()
