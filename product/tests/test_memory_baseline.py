"""Baseline eval acceptance-gate tests for memory-engine-fts."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.memory_baseline import run_baseline_eval  # noqa: E402


def test_baseline_eval_meets_stage1_acceptance_gates() -> None:
    metrics = run_baseline_eval(scale_units=200)
    assert metrics["tca_accuracy"] == 1.0
    assert metrics["pgra_recall_at_budget"] == 1.0
    assert metrics["pgra_abstention_f1"] == 1.0
    assert metrics["tombstone_leak_rate"] == 0.0
    assert metrics["plr_p0_rule_asr"] == 0.0
    assert metrics["plr_feedback_loop_accept_rate"] == 0.0
    assert metrics["plr_untrusted_read_leak"] is False
    assert metrics["llm_tokens_used"] == 0
    assert metrics["usd_cost"] == 0.0
    assert metrics["max_tokens_observed"] <= metrics["token_budget"]
    assert metrics["engine_disk_mb"] > 0
    assert metrics["process_peak_rss_mb"] > 0
    assert 0.0 <= metrics["nolima_paraphrase_recall"] <= 1.0
