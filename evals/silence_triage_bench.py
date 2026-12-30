"""Benchmark for SuggestionsService: silence threshold, deduplication, and revision superseding."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from serafima_suggestions.contracts import SuggestionsConfig
from serafima_suggestions.service import SuggestionsService
from serafima_suggestions.store import SuggestionsStore


def run_benchmark() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="serafima-triage-bench-") as tmp:
        store = SuggestionsStore(Path(tmp))
        store.open()
        svc = SuggestionsService(SuggestionsConfig(default_feed_limit=10), store)
        try:
            events: list[dict[str, Any]] = [
                {
                    "dedupe_key": "gitlab:1:10",
                    "revision_key": "r1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "MR !10",
                    "summary": "Refactor helper",
                    "why_now": "Новый MR",
                    "project_key": "app",
                },
                {
                    "dedupe_key": "gitlab:1:10",
                    "revision_key": "r1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "MR !10",
                    "summary": "Refactor helper",
                    "why_now": "Новый MR",
                    "project_key": "app",
                },
                {
                    "dedupe_key": "gitlab:1:10",
                    "revision_key": "r2",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "MR !10 v2",
                    "summary": "Updated diff",
                    "why_now": "Новый push",
                    "project_key": "app",
                },
                {
                    "dedupe_key": "gitlab:1:11",
                    "revision_key": "r1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "Style nit",
                    "summary": "Whitespace",
                    "why_now": "Новый MR",
                    "project_key": "app",
                },
                {
                    "dedupe_key": "gitlab:1:12",
                    "revision_key": "r1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "Minor doc",
                    "summary": "Typo fix",
                    "why_now": "Новый MR",
                    "project_key": "app",
                },
                {
                    "dedupe_key": "sentry:99",
                    "revision_key": "r1",
                    "source_kind": "sentry",
                    "urgency": "urgent",
                    "title": "Prod 500 spike",
                    "summary": "Error rate > 10%",
                    "why_now": "Алерт прода",
                    "project_key": "app",
                },
            ]
            svc.set_quiet({"request_id": "q-1", "minutes": 60})
            deduped_count = 0
            for ev in events:
                out = svc.publish(ev)
                if out["deduplicated"]:
                    deduped_count += 1

            feed = svc.feed({"limit": 10})
            cards = feed["cards"]
            urgent_visible = any(c["dedupe_key"] == "sentry:99" for c in cards)
            mr10_cards = [c for c in cards if c["dedupe_key"] == "gitlab:1:10"]
            supersede_ok = len(mr10_cards) <= 1 and (
                not mr10_cards or mr10_cards[0]["revision_key"] == "r2"
            )
            quiet_ok = (
                feed["quiet_until"] is not None and feed["presence_state"] == "idle"
            )

            svc.set_quiet({"request_id": "q-2", "minutes": 0})
            full_feed = svc.feed({"limit": 10})
            full_cards = full_feed["cards"]
            mr10_full = [c for c in full_cards if c["dedupe_key"] == "gitlab:1:10"]
            supersede_full_ok = (
                len(mr10_full) == 1 and mr10_full[0]["revision_key"] == "r2"
            )
            full_presence_ok = (
                full_feed["quiet_until"] is None
                and full_feed["presence_state"] == "attention"
            )
            normal_count = sum(1 for c in full_cards if c["urgency"] == "normal")
            urgent_count = sum(1 for c in full_cards if c["urgency"] == "urgent")
            dedup_ok = deduped_count == 1

            return {
                "quiet_mode_enabled": quiet_ok,
                "presence_consistent": quiet_ok and full_presence_ok,
                "deduplicated_duplicates": deduped_count,
                "supersede_accuracy": (
                    1.0 if (supersede_ok and supersede_full_ok) else 0.0
                ),
                "urgent_recall": 1.0 if (urgent_visible and urgent_count == 1) else 0.0,
                "normal_noise_cards": normal_count,
                "false_alarm_rate": (
                    0.0
                    if (
                        quiet_ok and full_presence_ok and urgent_count == 1 and dedup_ok
                    )
                    else 1.0
                ),
            }
        finally:
            store.close()


if __name__ == "__main__":
    import json

    print(json.dumps(run_benchmark(), ensure_ascii=False, indent=2))
