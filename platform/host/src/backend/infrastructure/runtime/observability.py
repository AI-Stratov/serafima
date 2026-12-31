"""Structured JSONL, OTLP/JSON export, and metrics aggregation over TraceStore."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from infrastructure.runtime.trace import TraceStore


def _iso_to_ns(value: object) -> int:
    if not isinstance(value, str) or not value:
        return 0
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return 0
    return int(dt.timestamp() * 1_000_000_000)


def _duration_ms(start: object, end: object) -> float:
    start_ns = _iso_to_ns(start)
    end_ns = _iso_to_ns(end)
    if start_ns <= 0 or end_ns <= 0 or end_ns < start_ns:
        return 0.0
    return round((end_ns - start_ns) / 1_000_000.0, 3)


def _hex_id(raw: str, length: int) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:length]


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((len(sorted_vals) - 1) * p))))
    return round(sorted_vals[idx], 3)


def _filter_epoch(
    rows: list[dict[str, object]], epoch: str | None
) -> list[dict[str, object]]:
    if epoch is None:
        return rows
    return [row for row in rows if row.get("epoch") == epoch]


def summarize_metrics(
    store: TraceStore, *, epoch: str | None = None
) -> dict[str, object]:
    calls = _filter_epoch(store.read_calls(), epoch)
    events = _filter_epoch(store.read_events(), epoch)

    errors_by_code: Counter[str] = Counter()
    latencies_by_contract: dict[str, list[float]] = defaultdict(list)
    steps_by_run: Counter[str] = Counter()
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    cached_prompt_tokens = 0
    reasoning_tokens = 0
    reasoning_seen_count = 0
    valid_completions = 0
    finish_reasons: Counter[str] = Counter()
    model_events = 0

    for call in calls:
        run_id = str(call.get("run_id") or "")
        if run_id:
            steps_by_run[run_id] += 1
        contract = str(call.get("contract") or "unknown")
        latencies_by_contract[contract].append(
            _duration_ms(call.get("started_at"), call.get("finished_at"))
        )
        err_raw = call.get("error")
        if isinstance(err_raw, str) and err_raw:
            try:
                err_obj = json.loads(err_raw)
                if isinstance(err_obj, dict) and isinstance(err_obj.get("code"), str):
                    errors_by_code[err_obj["code"]] += 1
                else:
                    errors_by_code["unknown"] += 1
            except ValueError:
                errors_by_code["unknown"] += 1

    for event in events:
        if event.get("kind") not in ("model.response", "model.failure"):
            continue
        model_events += 1
        payload_raw = event.get("payload")
        if not isinstance(payload_raw, str):
            continue
        try:
            payload = json.loads(payload_raw)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        if event.get("kind") == "model.failure" and isinstance(
            payload.get("error_code"), str
        ):
            errors_by_code[payload["error_code"]] += 1
        elif event.get("kind") == "model.response":
            valid_completions += 1
        if payload.get("reasoning_seen") is True:
            reasoning_seen_count += 1
        finish_reason = payload.get("finish_reason")
        if isinstance(finish_reason, str) and finish_reason:
            finish_reasons[finish_reason] += 1
        usage = payload.get("usage")
        if isinstance(usage, dict):
            if isinstance(usage.get("prompt_tokens"), int):
                prompt_tokens += usage["prompt_tokens"]
            if isinstance(usage.get("completion_tokens"), int):
                completion_tokens += usage["completion_tokens"]
            if isinstance(usage.get("total_tokens"), int):
                total_tokens += usage["total_tokens"]
            if isinstance(usage.get("cached_prompt_tokens"), int):
                cached_prompt_tokens += usage["cached_prompt_tokens"]
            if isinstance(usage.get("reasoning_tokens"), int):
                reasoning_tokens += usage["reasoning_tokens"]

    latency_summary: dict[str, dict[str, float | int]] = {}
    for contract, vals in sorted(latencies_by_contract.items()):
        ordered = sorted(vals)
        latency_summary[contract] = {
            "count": len(ordered),
            "p50_ms": _percentile(ordered, 0.50),
            "p95_ms": _percentile(ordered, 0.95),
            "max_ms": round(ordered[-1], 3),
        }

    return {
        "epoch": epoch,
        "total_calls": len(calls),
        "total_runs": len(steps_by_run),
        "avg_steps_per_run": (
            round(sum(steps_by_run.values()) / len(steps_by_run), 2)
            if steps_by_run
            else 0.0
        ),
        "model_events": model_events,
        "reasoning_seen_count": reasoning_seen_count,
        "finish_reasons": dict(sorted(finish_reasons.items())),
        "vcr": (round(valid_completions / model_events, 4) if model_events else 0.0),
        "tokens": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cached_prompt_tokens": cached_prompt_tokens,
            "reasoning_tokens": reasoning_tokens,
        },
        "errors_by_code": dict(sorted(errors_by_code.items())),
        "latency_by_contract": latency_summary,
    }


def export_jsonl(
    store: TraceStore, output_path: Path, *, epoch: str | None = None
) -> int:
    calls = _filter_epoch(store.read_calls(), epoch)
    events = _filter_epoch(store.read_events(), epoch)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with output_path.open("w", encoding="utf-8") as stream:
        for call in calls:
            record = {
                "record_type": "call",
                "duration_ms": _duration_ms(
                    call.get("started_at"), call.get("finished_at")
                ),
                **call,
            }
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
        for event in events:
            record = {"record_type": "event", **event}
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    return count


def export_otlp_json(
    store: TraceStore,
    output_path: Path,
    *,
    epoch: str | None = None,
    service_name: str = "serafima",
) -> dict[str, object]:
    calls = _filter_epoch(store.read_calls(), epoch)
    events = _filter_epoch(store.read_events(), epoch)
    events_by_call: dict[str, list[dict[str, object]]] = defaultdict(list)
    for event in events:
        cid = event.get("call_id")
        if isinstance(cid, str) and cid:
            events_by_call[cid].append(event)

    spans: list[dict[str, Any]] = []
    for call in calls:
        call_id = str(call.get("call_id") or "")
        run_id = str(call.get("run_id") or call_id)
        parent = call.get("parent_call_id")
        start_ns = _iso_to_ns(call.get("started_at"))
        end_ns = max(start_ns, _iso_to_ns(call.get("finished_at")))
        state = str(call.get("state") or "")
        attrs: list[dict[str, Any]] = [
            {
                "key": "serafima.contract",
                "value": {"stringValue": str(call.get("contract") or "")},
            },
            {
                "key": "serafima.provider",
                "value": {"stringValue": str(call.get("provider_instance") or "")},
            },
            {
                "key": "serafima.state",
                "value": {"stringValue": state},
            },
        ]
        for ev in events_by_call.get(call_id, []):
            if ev.get("kind") != "model.response":
                continue
            try:
                payload = json.loads(str(ev.get("payload") or "{}"))
            except ValueError:
                continue
            usage = payload.get("usage") if isinstance(payload, dict) else None
            if isinstance(usage, dict):
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    if isinstance(usage.get(key), int):
                        attrs.append(
                            {
                                "key": f"gen_ai.usage.{key}",
                                "value": {"intValue": str(usage[key])},
                            }
                        )
        span: dict[str, Any] = {
            "traceId": _hex_id(run_id, 32),
            "spanId": _hex_id(call_id, 16),
            "name": str(call.get("contract") or "call"),
            "kind": 1,
            "startTimeUnixNano": str(start_ns),
            "endTimeUnixNano": str(end_ns),
            "attributes": attrs,
            "status": {"code": 2 if state == "failed" else 1},
        }
        if isinstance(parent, str) and parent:
            span["parentSpanId"] = _hex_id(parent, 16)
        spans.append(span)

    otlp: dict[str, object] = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {
                            "key": "service.name",
                            "value": {"stringValue": service_name},
                        }
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "serafima.host.trace"},
                        "spans": spans,
                    }
                ],
            }
        ]
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(otlp, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return otlp


def export_benchmark_traces(
    store: TraceStore,
    output_dir: Path,
    *,
    epoch: str | None = None,
    trajectory_steps: Sequence[dict[str, object]] | None = None,
) -> dict[str, int]:
    """Export separate transactions.jsonl and trajectory.jsonl artifacts for benchmarks."""
    calls = _filter_epoch(store.read_calls(), epoch)
    events = _filter_epoch(store.read_events(), epoch)
    output_dir.mkdir(parents=True, exist_ok=True)
    tx_path = output_dir / "transactions.jsonl"
    traj_path = output_dir / "trajectory.jsonl"

    tx_count = 0
    with tx_path.open("w", encoding="utf-8") as stream:
        for event in events:
            if event.get("kind") not in ("model.response", "model.failure"):
                continue
            payload_raw = event.get("payload")
            payload: dict[str, object] = {}
            if isinstance(payload_raw, str):
                try:
                    parsed = json.loads(payload_raw)
                    if isinstance(parsed, dict):
                        payload = parsed
                except ValueError:
                    payload = {}
            usage = (
                payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            )
            record = {
                "ts": event.get("at"),
                "epoch": event.get("epoch"),
                "run_id": event.get("run_id"),
                "kind": event.get("kind"),
                "status": payload.get("status"),
                "requested_alias": payload.get("requested_alias"),
                "observed_model": payload.get("observed_model"),
                "finish_reason": payload.get("finish_reason"),
                "provider_finish_reason": payload.get("provider_finish_reason"),
                "reasoning_seen": payload.get("reasoning_seen"),
                "stream_complete": payload.get("stream_complete"),
                "discarded_partial_calls": payload.get("discarded_partial_calls"),
                "prompt_tokens": (
                    usage.get("prompt_tokens") if isinstance(usage, dict) else None
                ),
                "completion_tokens": (
                    usage.get("completion_tokens") if isinstance(usage, dict) else None
                ),
                "cached_prompt_tokens": (
                    usage.get("cached_prompt_tokens")
                    if isinstance(usage, dict)
                    else None
                ),
                "reasoning_tokens": (
                    usage.get("reasoning_tokens") if isinstance(usage, dict) else None
                ),
                "wall_ms": payload.get("total_ms"),
                "error_code": payload.get("error_code"),
            }
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            tx_count += 1

    traj_count = 0
    with traj_path.open("w", encoding="utf-8") as stream:
        if trajectory_steps is not None:
            for step in trajectory_steps:
                stream.write(json.dumps(step, ensure_ascii=False) + "\n")
                traj_count += 1
        else:
            for call in calls:
                err_raw = call.get("error")
                err_code: str | None = None
                exec_state: str | None = None
                if isinstance(err_raw, str) and err_raw:
                    try:
                        err_obj = json.loads(err_raw)
                        if isinstance(err_obj, dict):
                            if isinstance(err_obj.get("code"), str):
                                err_code = err_obj["code"]
                            details = err_obj.get("details")
                            if isinstance(details, dict) and isinstance(
                                details.get("execution_state"), str
                            ):
                                exec_state = details["execution_state"]
                    except ValueError:
                        err_code = "unknown"
                step = {
                    "ts": call.get("started_at"),
                    "finished_at": call.get("finished_at"),
                    "duration_ms": _duration_ms(
                        call.get("started_at"), call.get("finished_at")
                    ),
                    "epoch": call.get("epoch"),
                    "run_id": call.get("run_id"),
                    "contract": call.get("contract"),
                    "provider": call.get("provider"),
                    "state": call.get("state"),
                    "error_code": err_code,
                    "execution_state": exec_state,
                    "input": call.get("input"),
                    "result": call.get("result"),
                }
                stream.write(json.dumps(step, ensure_ascii=False) + "\n")
                traj_count += 1

    return {"transactions": tx_count, "trajectory": traj_count}
