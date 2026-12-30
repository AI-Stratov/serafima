"""Tests for serafima.suggestions plugin."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from serafima_plugin_api import CallContext, PackageIdentity

from serafima_suggestions.plugin import create

CTX = CallContext("run-sug", "call-sug", None)


def _env(
    state_dir: Path, call_fn=None, bindings: set[str] | None = None
) -> SimpleNamespace:
    async def unexpected(*args):
        raise AssertionError("Unrequested call")

    bound = bindings if bindings is not None else set()
    return SimpleNamespace(
        state_dir=state_dir,
        instance_id="suggestions",
        call=call_fn or unexpected,
        has_binding=lambda alias: alias in bound,
        artifact=PackageIdentity(
            "serafima-suggestions",
            "0.1.0",
            "serafima_suggestions",
            "editable",
            "b" * 64,
            None,
        ),
    )


@pytest.mark.asyncio
async def test_presence_transitions_silence_threshold_and_revision_dedupe(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    plugin = create({}, _env(state_dir))
    await plugin.open()
    try:
        assert len(plugin.contributions) == 5
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "idle"

        working = await plugin.provides["suggestions.task.v1"](
            {
                "action": "start",
                "task_id": "t-1",
                "source_kind": "gitlab",
                "label": "Разбираю !758 в sample-web",
            },
            CTX,
        )
        assert working["presence_state"] == "working"
        assert len(working["active_tasks"]) == 1

        silent = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:758",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "silent_status",
                "title": "sample-web !758 проверен",
                "summary": "Тихо: замечаний по !758 нет.",
                "why_now": "Авторевью завершено",
            },
            CTX,
        )
        assert silent["deduplicated"] is False

        after_finish = await plugin.provides["suggestions.task.v1"](
            {"action": "finish", "task_id": "t-1"},
            CTX,
        )
        assert after_finish["presence_state"] == "idle"
        assert after_finish["cards"] == []
        assert after_finish["quiet_summary"] == "Тихо: замечаний по !758 нет."

        normal = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:759",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Проверить ретраи в !759",
                "summary": "Найдено замечание P2.",
                "why_now": "Новый коммит в !759",
                "project_key": "sample-web",
                "actions": [
                    {
                        "kind": "open_url",
                        "label": "Открыть MR",
                        "url": "https://git.example/team/sample-web/-/merge_requests/759",
                    }
                ],
            },
            CTX,
        )
        # Idempotent replay on same (dedupe_key, revision_key)
        dup = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:759",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Проверить ретраи в !759",
                "summary": "Найдено замечание P2.",
                "why_now": "Новый коммит в !759",
            },
            CTX,
        )
        assert dup["deduplicated"] is True
        assert dup["card"]["suggestion_id"] == normal["card"]["suggestion_id"]

        urgent = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:760",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "urgent",
                "title": "Риск падения в !760",
                "summary": "Подтверждена ошибка P1.",
                "why_now": "Критический дефект",
            },
            CTX,
        )
        # Supersede !759 with new revision
        newer_759 = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:759",
                "revision_key": "rev-2",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Новый пуш в !759",
                "summary": "Замечание P2 обновлено.",
                "why_now": "Новый коммит",
            },
            CTX,
        )

        feed = await plugin.provides["suggestions.feed.v1"]({}, CTX)
        assert feed["presence_state"] == "attention"
        assert [c["suggestion_id"] for c in feed["cards"]] == [
            urgent["card"]["suggestion_id"],
            newer_759["card"]["suggestion_id"],
        ]

        # DND silences attention badge without hiding cards
        await plugin.provides["suggestions.quiet.v1"](
            {"request_id": "q-1", "minutes": 30}, CTX
        )
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "idle"
        await plugin.provides["suggestions.quiet.v1"](
            {"request_id": "q-2", "minutes": 0}, CTX
        )
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "attention"

        # Degraded overrides attention
        await plugin.provides["suggestions.task.v1"](
            {"action": "set_degraded", "reason": "gitlab_timeout"}, CTX
        )
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "degraded"
        await plugin.provides["suggestions.task.v1"]({"action": "clear_degraded"}, CTX)

        await plugin.provides["suggestions.mutate.v1"](
            {
                "request_id": "m-1",
                "suggestion_id": urgent["card"]["suggestion_id"],
                "action": "dismiss",
            },
            CTX,
        )
        await plugin.provides["suggestions.mutate.v1"](
            {
                "request_id": "m-2",
                "suggestion_id": newer_759["card"]["suggestion_id"],
                "action": "mark_acted",
            },
            CTX,
        )
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "idle"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_feedback_creates_disabled_rule_candidate_and_persists(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, dict]] = []

    async def fake_call(alias: str, payload: dict, context):
        calls.append((alias, payload))
        return {"status": "ok", "rule": {"rule_id": "rule-cand-1", **payload}}

    state_dir = tmp_path / "state"
    plugin = create({}, _env(state_dir, fake_call, {"company_context_upsert"}))
    await plugin.open()
    try:
        published = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:800",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Проверка стиля",
                "summary": "Шумное замечание.",
                "why_now": "Новый MR",
                "project_key": "sample-web",
            },
            CTX,
        )
        fb = await plugin.provides["suggestions.feedback.v1"](
            {
                "request_id": "fb-req-1",
                "suggestion_id": published["card"]["suggestion_id"],
                "verdict": "noise",
                "note": "Не пиши замечания про пустые строки в миграциях.",
            },
            CTX,
        )
        assert fb["feedback"]["rule_candidate_id"] == "rule-cand-1"
        assert len(calls) == 1
        assert calls[0][0] == "company_context_upsert"
        assert calls[0][1]["enabled"] is False
        assert calls[0][1]["scope_kind"] == "project"
        assert calls[0][1]["project_key"] == "sample-web"
    finally:
        await plugin.close()

    reopened = create({}, _env(state_dir))
    await reopened.open()
    try:
        journal = await reopened.provides["suggestions.feedback.list.v1"](
            {"limit": 10}, CTX
        )
        assert len(journal["items"]) == 1
        assert journal["items"][0]["rule_candidate_id"] == "rule-cand-1"

        # Jira silent_status must not hijack quiet_summary, and resolve_dedupe closes open cards
        await reopened.provides["suggestions.mutate.v1"](
            {
                "request_id": "close-800",
                "suggestion_id": published["card"]["suggestion_id"],
                "action": "dismiss",
            },
            CTX,
        )
        await reopened.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:801",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "silent_status",
                "title": "Тихое MR",
                "summary": "Тихо: по GitLab вопросов нет.",
                "why_now": "Авторевью",
            },
            CTX,
        )
        await reopened.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-500",
                "revision_key": "rev-1",
                "source_kind": "jira",
                "urgency": "silent_status",
                "title": "SIG-500 спокойная",
                "summary": "Шумная задача Jira",
                "why_now": "Опрос",
            },
            CTX,
        )
        idle_feed = await reopened.provides["suggestions.feed.v1"]({}, CTX)
        assert idle_feed["quiet_summary"] == "Тихо: по GitLab вопросов нет."

        await reopened.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-501",
                "revision_key": "rev-1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-501 срочно",
                "summary": "Блокер",
                "why_now": "Приоритет",
            },
            CTX,
        )
        open_feed = await reopened.provides["suggestions.feed.v1"]({}, CTX)
        assert open_feed["total_open"] == 1
        assert open_feed["quiet_summary"] is None
        closed = await reopened.provides["suggestions.resolve_dedupe.v1"](
            {"dedupe_key": "jira:SIG-501", "state": "acted"}, CTX
        )
        assert closed["closed"] == 1
        assert (await reopened.provides["suggestions.feed.v1"]({}, CTX))[
            "total_open"
        ] == 0

        tools = await reopened.provides["tools.list.v1"](
            {"invocation_context": {}}, CTX
        )
        assert [t["name"] for t in tools["tools"]] == ["suggestions_feed_read"]
        read_res = await reopened.provides["tools.call.v1"](
            {
                "name": "suggestions_feed_read",
                "arguments": {"limit": 5},
                "tool_call_id": "tc-feed-1",
                "invocation_context": {},
            },
            CTX,
        )
        assert read_res["status"] == "ok"
        assert "presence_state" in read_res["content"]

        unknown_res = await reopened.provides["tools.call.v1"](
            {
                "name": "other_tool",
                "arguments": {},
                "tool_call_id": "tc-feed-2",
                "invocation_context": {},
            },
            CTX,
        )
        assert unknown_res["status"] == "error"
        assert unknown_res["code"] == "unknown_tool"

        # Slashes in card project_key normalize to repo key, and non-UTC expires_at normalizes to UTC
        slash_calls: list[dict] = []

        async def slash_upsert(alias: str, payload: dict, context):
            slash_calls.append(payload)
            return {"status": "ok", "rule": {"rule_id": "rule-slash", **payload}}

        slash_plugin = create(
            {},
            _env(tmp_path / "slash-state", slash_upsert, {"company_context_upsert"}),
        )
        await slash_plugin.open()
        try:
            slash_card = await slash_plugin.provides["suggestions.publish.v1"](
                {
                    "dedupe_key": "gitlab:17:910",
                    "revision_key": "rev-1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "Проверка namespace",
                    "summary": "Шум",
                    "why_now": "Новый MR",
                    "project_key": "team/sample-web",
                    "expires_at": "2020-01-01T02:00:00+03:00",
                },
                CTX,
            )
            assert slash_card["card"]["expires_at"].endswith("+00:00")
            active_card = await slash_plugin.provides["suggestions.publish.v1"](
                {
                    "dedupe_key": "gitlab:17:911",
                    "revision_key": "rev-1",
                    "source_kind": "gitlab",
                    "urgency": "normal",
                    "title": "Живой MR",
                    "summary": "Шум",
                    "why_now": "Новый MR",
                    "project_key": "team/sample-web",
                },
                CTX,
            )
            fb_res = await slash_plugin.provides["suggestions.feedback.v1"](
                {
                    "request_id": "fb-slash-1",
                    "suggestion_id": active_card["card"]["suggestion_id"],
                    "verdict": "noise",
                    "note": "Игнорируй автоген",
                },
                CTX,
            )
            fb_replay = await slash_plugin.provides["suggestions.feedback.v1"](
                {
                    "request_id": "fb-slash-1",
                    "suggestion_id": active_card["card"]["suggestion_id"],
                    "verdict": "noise",
                    "note": "Игнорируй автоген",
                },
                CTX,
            )
            assert "rule_candidate" in fb_res
            assert fb_replay == fb_res
            assert slash_calls[0]["project_key"] == "sample-web"
            assert slash_calls[0]["scope_kind"] == "project"
        finally:
            await slash_plugin.close()
    finally:
        await reopened.close()


@pytest.mark.asyncio
async def test_active_task_ttl_reconcile_source_and_feed_push(tmp_path: Path) -> None:
    push_events: list[dict] = []

    async def call(alias: str, payload: dict, context):
        if alias == "company_context_upsert":
            return {"status": "ok", "rule": {"rule_id": "rule-1", **payload}}
        if alias == "feed_push":
            push_events.append(payload)
            return {"delivered": 1}
        raise AssertionError(f"unexpected alias {alias}")

    plugin = create(
        {"active_task_ttl_seconds": 10},
        _env(
            tmp_path / "push-state",
            call,
            {"company_context_upsert", "feed_push"},
        ),
    )
    await plugin.open()
    try:
        # Expired task is pruned so presence reverts from working to idle
        await plugin.provides["suggestions.task.v1"](
            {
                "action": "start",
                "task_id": "stuck-task",
                "source_kind": "jira",
                "label": "Зависшая задача",
            },
            CTX,
        )
        assert (await plugin.provides["suggestions.feed.v1"]({}, CTX))[
            "presence_state"
        ] == "working"
        plugin._service._task_deadlines["stuck-task"] = 0.0
        idle = await plugin.provides["suggestions.feed.v1"]({}, CTX)
        assert idle["presence_state"] == "idle"
        assert idle["active_tasks"] == []

        # Reconcile closes unseen jira:* cards while leaving gitlab:* untouched
        await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-1",
                "revision_key": "r1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-1 открыта",
                "summary": "Актуальная",
                "why_now": "Приоритет",
            },
            CTX,
        )
        await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-2",
                "revision_key": "r1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-2 закрылась",
                "summary": "Исчезла из Unresolved JQL",
                "why_now": "Приоритет",
            },
            CTX,
        )
        await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:1",
                "revision_key": "r1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "MR !1",
                "summary": "Есть вопрос",
                "why_now": "Новый MR",
            },
            CTX,
        )
        rec = await plugin.provides["suggestions.reconcile_source.v1"](
            {"source_kind": "jira", "active_dedupe_keys": ["jira:SIG-1"]}, CTX
        )
        assert rec["closed"] == 1
        assert rec["closed_keys"] == ["jira:SIG-2"]
        feed_after = await plugin.provides["suggestions.feed.v1"]({}, CTX)
        open_titles = [c["title"] for c in feed_after["cards"]]
        assert "SIG-1 открыта" in open_titles
        assert "MR !1" in open_titles
        assert "SIG-2 закрылась" not in open_titles
        assert any(
            ev["topic"] == "suggestions.feed" and ev["payload"]["total_open"] == 2
            for ev in push_events
        )

        # No-op reconcile (closed == 0) and deduplicated publish must not push
        before_count = len(push_events)
        noop_rec = await plugin.provides["suggestions.reconcile_source.v1"](
            {"source_kind": "jira", "active_dedupe_keys": ["jira:SIG-1"]}, CTX
        )
        assert noop_rec["closed"] == 0
        dup_pub = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-1",
                "revision_key": "r1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-1 открыта",
                "summary": "Актуальная",
                "why_now": "Приоритет",
            },
            CTX,
        )
        assert dup_pub["deduplicated"] is True
        assert len(push_events) == before_count

        # Reconcile-closed card reopens on subsequent poll, while user-dismissed stays closed
        reopened_sig2 = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-2",
                "revision_key": "r1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-2 вернулась",
                "summary": "Снова в JQL",
                "why_now": "Приоритет",
            },
            CTX,
        )
        assert reopened_sig2["deduplicated"] is False
        assert reopened_sig2["card"]["state"] == "open"
        assert len(push_events) == before_count + 1

        await plugin.provides["suggestions.mutate.v1"](
            {
                "request_id": "user-dismiss-sig2",
                "suggestion_id": reopened_sig2["card"]["suggestion_id"],
                "action": "dismiss",
            },
            CTX,
        )
        suppressed = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "jira:SIG-2",
                "revision_key": "r1",
                "source_kind": "jira",
                "urgency": "urgent",
                "title": "SIG-2 вернулась",
                "summary": "Снова в JQL",
                "why_now": "Приоритет",
            },
            CTX,
        )
        assert suppressed["deduplicated"] is True
        assert suppressed["card"]["state"] == "dismissed"

        await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:99:5",
                "revision_key": "r1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Other project MR !5",
                "summary": "Чужой проект",
                "why_now": "Открыт",
            },
            CTX,
        )
        scoped_rec = await plugin.provides["suggestions.reconcile_source.v1"](
            {
                "source_kind": "gitlab",
                "dedupe_prefix": "gitlab:17:",
                "active_dedupe_keys": [],
            },
            CTX,
        )
        assert scoped_rec["closed_keys"] == ["gitlab:17:1"]
        scoped_titles = [
            c["title"]
            for c in (await plugin.provides["suggestions.feed.v1"]({}, CTX))["cards"]
        ]
        assert "Other project MR !5" in scoped_titles

        await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:99:5",
                "revision_key": "r2",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Other project MR !5 v2",
                "summary": "Вторая ревизия",
                "why_now": "Обновлён",
            },
            CTX,
        )
        reverted_r1 = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:99:5",
                "revision_key": "r1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Other project MR !5 reverted",
                "summary": "Откат к первой ревизии",
                "why_now": "Force-push",
            },
            CTX,
        )
        assert reverted_r1["deduplicated"] is False
        assert reverted_r1["card"]["state"] == "open"

        # Stale degraded_reason is cleared on healthy restart
        await plugin.provides["suggestions.task.v1"](
            {"action": "set_degraded", "reason": "stale_err"}, CTX
        )
    finally:
        await plugin.close()

    restarted = create({}, _env(tmp_path / "push-state"))
    await restarted.open()
    try:
        fresh_feed = await restarted.provides["suggestions.feed.v1"]({}, CTX)
        assert fresh_feed["degraded_reason"] is None
        assert fresh_feed["presence_state"] != "degraded"
    finally:
        await restarted.close()


def test_store_migrates_legacy_table_missing_close_reason(tmp_path: Path) -> None:
    import sqlite3

    from serafima_suggestions.contracts import SuggestionsConfig
    from serafima_suggestions.service import SuggestionsService
    from serafima_suggestions.store import SuggestionsStore

    db_path = tmp_path / "suggestions.sqlite3"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE suggestions (
                suggestion_id TEXT PRIMARY KEY,
                dedupe_key TEXT NOT NULL,
                revision_key TEXT NOT NULL,
                source_kind TEXT NOT NULL,
                project_key TEXT,
                urgency TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                why_now TEXT NOT NULL,
                evidence_links_json TEXT NOT NULL,
                actions_json TEXT NOT NULL,
                state TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                snoozed_until TEXT,
                UNIQUE(dedupe_key, revision_key)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    store = SuggestionsStore(tmp_path)
    store.open()
    svc = SuggestionsService(SuggestionsConfig(default_feed_limit=10), store)
    try:
        pub = svc.publish(
            {
                "dedupe_key": "gitlab:1:99",
                "revision_key": "r1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "Legacy migration",
                "summary": "Check close_reason",
                "why_now": "Upgrade",
            }
        )
        assert pub["card"]["state"] == "open"
        svc.reconcile_source({"source_kind": "gitlab", "active_dedupe_keys": []})
        assert svc.feed({"limit": 10})["total_open"] == 0
    finally:
        store.close()


@pytest.mark.asyncio
async def test_suggestions_best_effort_memory_append_on_publish_and_feedback(
    tmp_path: Path,
) -> None:
    appended: list[dict] = []
    fail_memory = False

    async def call_stub(alias: str, payload: dict, context: object) -> dict:
        if alias == "company_context_upsert":
            return {"status": "ok", "rule": {"rule_id": "rc-1", "enabled": False}}
        assert alias == "memory_append"
        if fail_memory:
            raise RuntimeError("ledger unavailable")
        appended.append(payload)
        return {
            "unit": {"unit_id": f"u-{len(appended)}", "seq": len(appended)},
            "deduplicated": False,
        }

    env = _env(
        tmp_path / "mem-state",
        call_stub,
        {"company_context_upsert", "memory_append"},
    )
    plugin = create({}, env)
    await plugin.open()
    try:
        pub = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:800",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "project_key": "sample-web",
                "urgency": "normal",
                "title": "sample-web !800: проверить таймауты",
                "summary": "Добавлен retry.",
                "why_now": "Новый MR",
            },
            CTX,
        )
        assert pub["deduplicated"] is False
        assert len(appended) == 1
        assert appended[0]["unit_type"] == "observation"
        assert appended[0]["trust_tier"] == "system_of_record"

        await plugin.provides["suggestions.feedback.v1"](
            {
                "request_id": "fb-mem-1",
                "suggestion_id": pub["card"]["suggestion_id"],
                "verdict": "noise",
                "note": "Не шуми про стиль",
            },
            CTX,
        )
        assert len(appended) == 2
        assert appended[1]["unit_type"] == "observation"
        assert appended[1]["trust_tier"] == "user_explicit"
        assert appended[1]["source_system"] == "suggestions_feedback"

        fail_memory = True
        pub2 = await plugin.provides["suggestions.publish.v1"](
            {
                "dedupe_key": "gitlab:17:801",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "urgency": "normal",
                "title": "sample-web !801: работает при сбое памяти",
                "summary": "Публикация не падает.",
                "why_now": "Новый MR",
            },
            CTX,
        )
        assert pub2["deduplicated"] is False
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_project_reconcile_leaves_sibling_project_open(tmp_path):
    plugin = create({}, _env(tmp_path))
    await plugin.open()
    try:
        for project in ("api", "worker"):
            await plugin.provides["suggestions.publish.v1"](
                {
                    "source_kind": "sentry",
                    "project_key": project,
                    "dedupe_key": f"sentry:{project}",
                    "revision_key": "r1",
                    "title": project,
                    "why_now": "Error",
                    "summary": "New issue",
                    "urgency": "normal",
                },
                CTX,
            )
        result = await plugin.provides["suggestions.reconcile_source.v1"](
            {
                "source_kind": "sentry",
                "project_key": "worker",
                "active_dedupe_keys": [],
            },
            CTX,
        )
        assert result["closed_keys"] == ["sentry:worker"]
        feed = await plugin.provides["suggestions.feed.v1"]({}, CTX)
        assert [card["dedupe_key"] for card in feed["cards"]] == ["sentry:api"]
    finally:
        await plugin.close()
