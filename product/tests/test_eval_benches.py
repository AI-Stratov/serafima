"""Regression tests for engine_bench live-mode guard and silence_triage_bench contract."""

from __future__ import annotations

from evals import engine_bench, silence_triage_bench


def test_engine_bench_live_tool_loop_requires_tool_call() -> None:
    assert not engine_bench._live_tool_loop_passed(
        {"text": "Статус demo: ok", "tool_calls": 0, "model_calls": 2}, 0
    )
    assert not engine_bench._live_tool_loop_passed(
        {"text": "Статус demo: ok", "tool_calls": 1, "model_calls": 2}, 0
    )
    assert not engine_bench._live_tool_loop_passed(
        {"text": "Статус demo: ok", "tool_calls": 1, "model_calls": 1}, 1
    )
    assert not engine_bench._live_tool_loop_passed(
        {"text": "   ", "tool_calls": 1, "model_calls": 2}, 1
    )
    assert engine_bench._live_tool_loop_passed(
        {"text": "Статус demo: green", "tool_calls": 1, "model_calls": 2}, 1
    )


def test_silence_triage_bench_200_events_contract() -> None:
    res = silence_triage_bench.run_benchmark()
    assert res["n_events"] == 200
    assert res["n_urgent"] == 16
    assert res["urgent_recall"] == 1.0
    assert res["silent_suppression_rate"] == 1.0
    assert res["false_alarm_rate"] == 0.0
    assert res["supersede_accuracy"] == 1.0
    assert res["deduplicated_duplicates"] == 56
    assert res["reconcile_clean_rate"] == 1.0
    assert res["quiet_mode_enabled"] is True
    assert res["presence_consistent"] is True
