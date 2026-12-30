"""Deterministic contract stress check for SuggestionsService (200 pre-labeled events).

Checks deduplication, revision superseding, silent_status dismissal, quiet_mode orb
muting while keeping open cards in the feed, and reconcile_source cleanup. Urgency
classification lives in connectors and is not evaluated here.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from serafima_suggestions.contracts import SuggestionsConfig
from serafima_suggestions.service import SuggestionsService
from serafima_suggestions.store import SuggestionsStore

N_WINDOWS = 20
URGENT_WINDOWS = 16


def _event(
    dedupe_key: str,
    revision_key: str,
    source_kind: str,
    urgency: str,
    title: str,
    summary: str,
    why_now: str,
) -> dict[str, Any]:
    return {
        "dedupe_key": dedupe_key,
        "revision_key": revision_key,
        "source_kind": source_kind,
        "urgency": urgency,
        "title": title,
        "summary": summary,
        "why_now": why_now,
        "project_key": "app",
    }


def run_benchmark() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="serafima-triage-bench-") as tmp:
        store = SuggestionsStore(Path(tmp))
        store.open()
        svc = SuggestionsService(SuggestionsConfig(default_feed_limit=10), store)
        try:
            n_events = 0
            n_urgent = 0
            urgent_visible_ok = 0
            n_silent = 0
            silent_suppressed_ok = 0
            n_duplicates = 0
            deduplicated_duplicates = 0
            false_alarms = 0
            supersede_ok = 0
            supersede_total = 0
            quiet_checks = 0
            quiet_passed = 0
            presence_checks = 0
            presence_passed = 0
            reconcile_clean = 0

            for w in range(N_WINDOWS):
                quiet_active = w % 2 == 0
                svc.set_quiet(
                    {
                        "request_id": f"q-set-{w}",
                        "minutes": 60 if quiet_active else 0,
                    }
                )
                expected_presence = "idle" if quiet_active else "attention"

                if w < URGENT_WINDOWS:
                    urgent_key = f"sentry:{w}:p0"
                    out1 = svc.publish(
                        _event(
                            urgent_key,
                            "r1",
                            "sentry",
                            "urgent",
                            f"Prod 500 spike #{w}",
                            "Error rate > 10%",
                            "Алерт прода",
                        )
                    )
                    n_events += 1
                    n_urgent += 1
                    feed1 = svc.feed({"limit": 10})
                    urgent_visible = any(
                        c["dedupe_key"] == urgent_key and c["urgency"] == "urgent"
                        for c in feed1["cards"]
                    )
                    if (
                        not out1["deduplicated"]
                        and out1["card"]["state"] == "open"
                        and urgent_visible
                    ):
                        urgent_visible_ok += 1

                    out2 = svc.publish(
                        _event(
                            urgent_key,
                            "r1",
                            "sentry",
                            "urgent",
                            f"Prod 500 spike #{w}",
                            "Error rate > 10%",
                            "Алерт прода",
                        )
                    )
                    n_events += 1
                    n_duplicates += 1
                    feed2 = svc.feed({"limit": 10})
                    urgent_matches = [
                        c for c in feed2["cards"] if c["dedupe_key"] == urgent_key
                    ]
                    if out2["deduplicated"] and len(urgent_matches) == 1:
                        deduplicated_duplicates += 1
                    else:
                        false_alarms += 1
                else:
                    for tag in ("hb-a", "hb-b"):
                        hb_key = f"sync:{w}:{tag}"
                        hb_out = svc.publish(
                            _event(
                                hb_key,
                                "r1",
                                "sync",
                                "silent_status",
                                f"Heartbeat {tag}",
                                "OK",
                                "Фоновый пульс",
                            )
                        )
                        n_events += 1
                        n_silent += 1
                        hb_feed = svc.feed({"limit": 10})
                        if hb_out["card"]["state"] == "dismissed" and all(
                            c["dedupe_key"] != hb_key for c in hb_feed["cards"]
                        ):
                            silent_suppressed_ok += 1
                        else:
                            false_alarms += 1

                for tag in ("a", "b", "c"):
                    sync_key = f"sync:{w}:{tag}"
                    s_out = svc.publish(
                        _event(
                            sync_key,
                            "r1",
                            "sync",
                            "silent_status",
                            f"Sync {w}-{tag}",
                            "No changes",
                            "Фоновый опрос",
                        )
                    )
                    n_events += 1
                    n_silent += 1
                    s_feed = svc.feed({"limit": 10})
                    if s_out["card"]["state"] == "dismissed" and all(
                        c["dedupe_key"] != sync_key for c in s_feed["cards"]
                    ):
                        silent_suppressed_ok += 1
                    else:
                        false_alarms += 1

                mr_key = f"gitlab:{w}:mr"
                svc.publish(
                    _event(
                        mr_key,
                        "r1",
                        "gitlab",
                        "normal",
                        f"MR !{w}",
                        "Refactor helper",
                        "Новый MR",
                    )
                )
                n_events += 1
                mr_feed = svc.feed({"limit": 10})
                presence_checks += 1
                mr_presence_ok = mr_feed["presence_state"] == expected_presence
                if mr_presence_ok:
                    presence_passed += 1
                elif quiet_active:
                    false_alarms += 1
                if quiet_active:
                    quiet_checks += 1
                    if mr_feed["quiet_until"] is not None and mr_presence_ok:
                        quiet_passed += 1

                mr_dup = svc.publish(
                    _event(
                        mr_key,
                        "r1",
                        "gitlab",
                        "normal",
                        f"MR !{w}",
                        "Refactor helper",
                        "Новый MR",
                    )
                )
                n_events += 1
                n_duplicates += 1
                if mr_dup["deduplicated"]:
                    deduplicated_duplicates += 1
                else:
                    false_alarms += 1

                svc.publish(
                    _event(
                        mr_key,
                        "r2",
                        "gitlab",
                        "normal",
                        f"MR !{w} v2",
                        "Updated diff",
                        "Новый push",
                    )
                )
                n_events += 1
                sup_feed = svc.feed({"limit": 10})
                mr_sup_cards = [
                    c for c in sup_feed["cards"] if c["dedupe_key"] == mr_key
                ]
                supersede_total += 1
                if len(mr_sup_cards) == 1 and mr_sup_cards[0]["revision_key"] == "r2":
                    supersede_ok += 1
                sup_presence_ok = sup_feed["presence_state"] == expected_presence
                presence_checks += 1
                if sup_presence_ok:
                    presence_passed += 1
                elif quiet_active:
                    false_alarms += 1

                nit_key = f"gitlab:{w}:nit"
                svc.publish(
                    _event(
                        nit_key,
                        "r1",
                        "gitlab",
                        "normal",
                        f"Style nit #{w}",
                        "Whitespace",
                        "Новый MR",
                    )
                )
                n_events += 1
                nit_feed = svc.feed({"limit": 10})
                nit_presence_ok = nit_feed["presence_state"] == expected_presence
                presence_checks += 1
                if nit_presence_ok:
                    presence_passed += 1
                elif quiet_active:
                    false_alarms += 1

                nit_dup = svc.publish(
                    _event(
                        nit_key,
                        "r1",
                        "gitlab",
                        "normal",
                        f"Style nit #{w}",
                        "Whitespace",
                        "Новый MR",
                    )
                )
                n_events += 1
                n_duplicates += 1
                if nit_dup["deduplicated"]:
                    deduplicated_duplicates += 1
                else:
                    false_alarms += 1

                if quiet_active:
                    svc.set_quiet({"request_id": f"q-off-{w}", "minutes": 0})
                    off_feed = svc.feed({"limit": 10})
                    presence_checks += 1
                    if (
                        off_feed["quiet_until"] is None
                        and off_feed["presence_state"] == "attention"
                    ):
                        presence_passed += 1

                svc.reconcile_source(
                    {"source_kind": "gitlab", "active_dedupe_keys": []}
                )
                svc.reconcile_source(
                    {"source_kind": "sentry", "active_dedupe_keys": []}
                )
                cleared = svc.feed({"limit": 10})
                if cleared["total_open"] == 0:
                    reconcile_clean += 1

            leak_denom = n_silent + n_duplicates + quiet_checks
            return {
                "n_events": n_events,
                "n_urgent": n_urgent,
                "n_silent": n_silent,
                "n_duplicates": n_duplicates,
                "quiet_mode_enabled": quiet_checks > 0 and quiet_passed == quiet_checks,
                "presence_consistent": presence_checks > 0
                and presence_passed == presence_checks,
                "deduplicated_duplicates": deduplicated_duplicates,
                "supersede_accuracy": round(
                    supersede_ok / supersede_total if supersede_total > 0 else 0.0, 4
                ),
                "reconcile_clean_rate": round(reconcile_clean / N_WINDOWS, 4),
                "urgent_recall": round(
                    urgent_visible_ok / n_urgent if n_urgent > 0 else 0.0, 4
                ),
                "silent_suppression_rate": round(
                    silent_suppressed_ok / n_silent if n_silent > 0 else 0.0, 4
                ),
                "false_alarm_rate": round(
                    false_alarms / leak_denom if leak_denom > 0 else 0.0, 4
                ),
            }
        finally:
            store.close()


if __name__ == "__main__":
    import json

    print(json.dumps(run_benchmark(), ensure_ascii=False, indent=2))
