"""Tests for company-context and suggestions bridges in integration-gitlab."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from serafima_plugin_api import PackageIdentity, ServiceError

from serafima_gitlab.application.review import ReviewService
from serafima_gitlab.infrastructure.reports import ReportStore
from serafima_gitlab.managed import create_assistant, create_assistant_with_jira
from serafima_gitlab.watch_contracts import canonical_sha256

from test_review_service import CTX, Reader, author, config, reviewer

PROJECT = {
    "instance_url": "https://git.example",
    "project_id": 17,
    "path_with_namespace": "team/sample-web",
}
PIN = {
    "project_id": 17,
    "mr_iid": 4,
    "source_project_id": 23,
    "target_project_id": 17,
    "version_id": 9,
    "base_sha": "a" * 40,
    "start_sha": "b" * 40,
    "head_sha": "c" * 40,
}


@pytest.mark.asyncio
async def test_review_service_forwards_company_context_and_survives_resolver_error(
    tmp_path,
) -> None:
    class FakeResolver:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail
            self.calls: list[dict] = []

        async def resolve(self, payload, context=None):
            self.calls.append(payload)
            if self.fail:
                raise ServiceError("unavailable", "context unavailable", {})
            return {
                "blocks": [
                    {
                        "source_ref": "rule:r-1",
                        "kind": "owner_rule",
                        "priority": 100,
                        "text": "Всегда проверяй идемпотентность.",
                    }
                ],
                "truncated": False,
                "applied_rule_ids": ["r-1"],
            }

    reader = Reader()
    a, r = author(), reviewer()
    resolver = FakeResolver()
    report = await ReviewService(
        reader,
        a,
        r,
        ReportStore(tmp_path / "ok"),
        config(),
        context_resolver=resolver,
    ).analyze(reader.value.web_url, CTX)

    assert len(resolver.calls) == 1
    assert resolver.calls[0]["scope"]["task_kind"] == "mr_review"
    assert report["applied_rule_ids"] == ["r-1"]
    for model in (a, r):
        system_prompt = model.calls[0][0][0]["content"]
        assert "company_context" in system_prompt
        user_payload = json.loads(model.calls[0][0][1]["content"])
        assert user_payload["company_context"][0]["source_ref"] == "rule:r-1"

    failing_resolver = FakeResolver(fail=True)
    fallback_report = await ReviewService(
        reader,
        author([]),
        reviewer(),
        ReportStore(tmp_path / "fail"),
        config(),
        context_resolver=failing_resolver,
    ).analyze(reader.value.web_url, CTX)
    assert fallback_report["status"] == "reviewed"
    assert fallback_report["applied_rule_ids"] == []
    assert any("контекст компании" in msg for msg in fallback_report["limitations"])


@pytest.mark.asyncio
async def test_watcher_publishes_task_and_suggestion_urgency_and_tolerates_errors(
    tmp_path, monkeypatch
) -> None:
    conn_dir = tmp_path / "conn"
    conn_dir.mkdir()
    monkeypatch.setenv("TEST_GITLAB_CONN_DIR", str(conn_dir))

    events: list[tuple[str, dict]] = []
    fail_suggestions = False

    async def fake_call(alias: str, payload: dict, context=None):
        events.append((alias, payload))
        if fail_suggestions and alias in {"suggestions_task", "suggestions_publish"}:
            raise ServiceError("unavailable", "suggestions down", {})
        return {"status": "ok"}

    env = SimpleNamespace(
        state_dir=tmp_path / "state",
        instance_id="gitlab",
        call=fake_call,
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.0",
            "serafima_gitlab",
            "editable",
            "c" * 64,
            None,
        ),
    )
    plugin = create_assistant({"connection_dir_env": "TEST_GITLAB_CONN_DIR"}, env)
    await plugin.open()
    try:
        item = {
            "inbox_id": "inbox-1",
            "mr_iid": 4,
            "mr_url": "https://git.example/team/sample-web/-/merge_requests/4",
            "project": PROJECT,
            "revision": PIN,
            "revision_sha256": canonical_sha256(PIN),
        }
        await plugin._watcher._notify_task("start", item)
        await plugin._watcher._publish_suggestion(
            item,
            {"findings": [], "assessment": "Замечаний нет"},
            "reviewed",
        )
        await plugin._watcher._publish_suggestion(
            item,
            {
                "findings": [
                    {
                        "severity": "P1",
                        "title": "Блокировка таблицы users",
                        "explanation": "ALTER TABLE возьмёт ACCESS EXCLUSIVE.",
                    }
                ],
                "assessment": "Нужны правки",
            },
            "reviewed",
        )
        await plugin._watcher._publish_suggestion(
            item,
            {"findings": [{"severity": "P2"}], "assessment": "Есть замечания"},
            "reviewed",
        )
        await plugin._watcher._notify_task("finish", item)
        await plugin._watcher._reconcile_suggestions(PROJECT, [{"mr_iid": 4}])

        assert [e[0] for e in events] == [
            "suggestions_task",
            "suggestions_publish",
            "suggestions_publish",
            "suggestions_publish",
            "suggestions_task",
            "suggestions_reconcile",
        ]
        assert events[5][1] == {
            "source_kind": "gitlab",
            "dedupe_prefix": "gitlab:17:",
            "active_dedupe_keys": ["gitlab:17:4"],
            "state": "acted",
        }
        assert events[0][1]["action"] == "start"
        assert events[1][1]["urgency"] == "silent_status"
        assert "не отвлекаться" in events[1][1]["title"]
        assert events[2][1]["urgency"] == "urgent"
        assert "Блокировка таблицы users" in events[2][1]["title"]
        assert events[2][1]["why_now"] == "Нужно внимание до мержа"
        assert events[3][1]["urgency"] == "normal"
        assert events[4][1]["action"] == "finish"

        fail_suggestions = True
        await plugin._watcher._notify_task("start", item)
        await plugin._watcher._publish_suggestion(
            item, {"findings": [], "assessment": "ok"}, "reviewed"
        )
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_review_service_forwards_linked_jira_issues_and_handles_errors(
    tmp_path, monkeypatch
) -> None:
    class FakeIssues:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail
            self.calls: list[dict] = []

        async def resolve_issues(self, payload, context=None):
            self.calls.append(payload)
            if self.fail:
                raise ServiceError("jira_unavailable", "jira down", {})
            return {
                "issues": [
                    {
                        "issue_key": "SIG-1692",
                        "summary": "Проверить блокировки Postgres",
                        "status": "In Progress",
                        "priority": "Blocker",
                        "browse_url": "https://jira.example/browse/SIG-1692",
                    }
                ],
                "issue_keys": ["SIG-1692"],
                "truncated": False,
            }

    reader = Reader()
    a, r = author(), reviewer()
    issues_port = FakeIssues()
    report = await ReviewService(
        reader,
        a,
        r,
        ReportStore(tmp_path / "jira-ok"),
        config(),
        issue_context=issues_port,
    ).analyze(reader.value.web_url, CTX)

    assert len(issues_port.calls) == 1
    assert report["status"] == "reviewed"
    assert report["linked_issues"][0]["issue_key"] == "SIG-1692"
    assert (
        report["linked_issues"][0]["browse_url"]
        == "https://jira.example/browse/SIG-1692"
    )
    for model in (a, r):
        system_prompt = model.calls[0][0][0]["content"]
        assert "linked_issues" in system_prompt
        user_payload = json.loads(model.calls[0][0][1]["content"])
        assert user_payload["linked_issues"][0]["issue_key"] == "SIG-1692"

    fallback = await ReviewService(
        reader,
        author([]),
        reviewer(),
        ReportStore(tmp_path / "jira-fail"),
        config(),
        issue_context=FakeIssues(fail=True),
    ).analyze(reader.value.web_url, CTX)
    assert fallback["status"] == "reviewed"
    assert any("Jira" in msg for msg in fallback["limitations"])

    class UnconfiguredIssues:
        async def resolve_issues(self, payload, context=None):
            raise ServiceError("jira_not_configured", "not configured", {})

    from dataclasses import replace as dc_replace

    branch_reader = Reader()
    branch_reader.value = dc_replace(
        branch_reader.value, source_branch="feature/SIG-1692-locks"
    )
    branch_port = FakeIssues()
    await ReviewService(
        branch_reader,
        author([]),
        reviewer(),
        ReportStore(tmp_path / "jira-branch"),
        config(),
        issue_context=branch_port,
    ).analyze(branch_reader.value.web_url, CTX)
    assert "feature/SIG-1692-locks" in branch_port.calls[0]["text"]

    unconf_report = await ReviewService(
        reader,
        author([]),
        reviewer(),
        ReportStore(tmp_path / "jira-unconf"),
        config(),
        issue_context=UnconfiguredIssues(),
    ).analyze(reader.value.web_url, CTX)
    assert not any("Jira" in msg for msg in unconf_report["limitations"])

    conn_dir = tmp_path / "conn-jira"
    conn_dir.mkdir()
    monkeypatch.setenv("TEST_GITLAB_JIRA_CONN_DIR", str(conn_dir))
    env = SimpleNamespace(
        state_dir=tmp_path / "state-jira",
        instance_id="gitlab",
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.0",
            "serafima_gitlab",
            "editable",
            "c" * 64,
            None,
        ),
    )
    plugin = create_assistant_with_jira(
        {"connection_dir_env": "TEST_GITLAB_JIRA_CONN_DIR"}, env
    )
    assert plugin.requires["issue_context"] == "jira.issue.context.v1"

    published: list[dict] = []

    async def fake_publish(payload, context=None):
        published.append(payload)
        return {"card": payload}

    plugin._suggestions_publish = fake_publish
    item = {
        "inbox_id": "in-jira-1",
        "mr_iid": 755,
        "mr_url": "https://git.example/team/sample-web/-/merge_requests/755",
        "revision_sha256": "a" * 64,
        "project": {"project_id": 17, "path_with_namespace": "team/sample-web"},
        "revision": {"head_sha": "b" * 40},
    }
    await plugin._watcher._publish_suggestion(item, report, "reviewed")
    assert "SIG-1692" in published[0]["why_now"]
    assert published[0]["evidence_links"] == [
        {
            "label": "MR !755",
            "url": "https://git.example/team/sample-web/-/merge_requests/755",
        },
        {
            "label": "Jira SIG-1692",
            "url": "https://jira.example/browse/SIG-1692",
        },
    ]


@pytest.mark.asyncio
async def test_assistant_gitlab_confirmed_comment_and_react_actions(
    tmp_path, monkeypatch
) -> None:
    import httpx
    from serafima_gitlab.infrastructure.http import GitLabHttp

    posted: list[tuple[str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append((request.method, request.url.path, request.read()))
        if request.url.path.endswith("/notes"):
            return httpx.Response(201, json={"id": 777})
        if request.url.path.endswith("/award_emoji"):
            return httpx.Response(201, json={"id": 888})
        return httpx.Response(404, json={})

    conn_dir = tmp_path / "conn-actions"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_GITLAB_ACTION_DIR", str(conn_dir))
    env = SimpleNamespace(
        state_dir=tmp_path / "state-actions",
        instance_id="gitlab",
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.0",
            "serafima_gitlab",
            "editable",
            "c" * 64,
            None,
        ),
    )
    plugin = create_assistant({"connection_dir_env": "TEST_GITLAB_ACTION_DIR"}, env)
    plugin._store.replace(
        {
            "request_id": "gl-conn-1",
            "expected_resource_revision": "g1",
            "base_url": "https://git.example",
            "token": "test-gitlab-token-1",
        }
    )

    from contextlib import asynccontextmanager
    from serafima_gitlab.infrastructure.reader import GitLabSnapshotReader

    @asynccontextmanager
    async def mock_op(selected=None):
        cfg = plugin._config
        from dataclasses import replace as dc_replace

        cfg = dc_replace(cfg, base_url="https://git.example")
        http = GitLabHttp(
            cfg, token="test-gitlab-token-1", transport=httpx.MockTransport(handler)
        )
        reader = GitLabSnapshotReader(cfg, tmp_path / "state-actions", http=http)
        try:
            yield cfg, reader
        finally:
            await reader.close()

    plugin._operation = mock_op  # type: ignore[method-assign]
    mr_url = "https://git.example/team/sample-web/-/merge_requests/755"

    # Write actions must NEVER leak into tools.list.v1
    tools = await plugin.provides["tools.list.v1"]({"invocation_context": {}}, CTX)
    tool_names = {item["name"] for item in tools["tools"]}
    assert tool_names == {"gitlab_mr_analyze"}

    # Bare confirmed=False AND bare confirmed=True without preview_token+content_hash are rejected
    for bare_flag in (False, True):
        with pytest.raises(ServiceError) as unconfirmed:
            await plugin.provides["gitlab.mr.comment.v1"](
                {
                    "request_id": f"c-bare-{bare_flag}",
                    "mr_url": mr_url,
                    "body": "LGTM",
                    "confirmed": bare_flag,
                },
                CTX,
            )
        assert unconfirmed.value.code == "confirmation_required"
    assert posted == []

    preview = await plugin.provides["gitlab.mr.comment.v1"](
        {
            "request_id": "c-p1",
            "operation": "preview",
            "mr_url": mr_url,
            "body": "LGTM",
        },
        CTX,
    )
    assert preview["status"] == "preview"
    assert preview["executed"] is False
    tok = preview["draft"]["preview_token"]
    content_hash = preview["draft"]["content_hash"]

    # Tampered text with old preview_token is rejected
    with pytest.raises(ServiceError) as tamper:
        await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "c-tamper",
                "operation": "confirm",
                "mr_url": mr_url,
                "body": "Подменённый текст",
                "preview_token": tok,
                "content_hash": content_hash,
            },
            CTX,
        )
    assert tamper.value.code == "content_hash_mismatch"
    assert posted == []

    res = await plugin.provides["gitlab.mr.comment.v1"](
        {
            "request_id": "c-1",
            "operation": "confirm",
            "mr_url": mr_url,
            "body": "LGTM",
            "preview_token": tok,
            "content_hash": content_hash,
        },
        CTX,
    )
    assert res["status"] == "executed" and res["executed"] is True
    assert res["receipt"]["status"] == "ok" and res["receipt"]["note_id"] == 777
    assert (
        await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "c-1",
                "operation": "confirm",
                "mr_url": mr_url,
                "body": "LGTM",
                "preview_token": tok,
                "content_hash": content_hash,
            },
            CTX,
        )
        == res
    )
    assert len(posted) == 1

    preview_other = await plugin.provides["gitlab.mr.comment.v1"](
        {
            "request_id": "c-p-other",
            "operation": "preview",
            "mr_url": mr_url,
            "body": "Другое",
        },
        CTX,
    )
    with pytest.raises(ServiceError) as conflict:
        await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "c-1",
                "operation": "confirm",
                "mr_url": mr_url,
                "body": "Другое",
                "preview_token": preview_other["draft"]["preview_token"],
                "content_hash": preview_other["draft"]["content_hash"],
            },
            CTX,
        )
    assert conflict.value.code == "request_id_conflict"

    react_preview = await plugin.provides["gitlab.mr.react.v1"](
        {
            "request_id": "r-p1",
            "operation": "preview",
            "mr_url": mr_url,
            "emoji": "thumbsup",
        },
        CTX,
    )
    assert react_preview["status"] == "preview"
    react_res = await plugin.provides["gitlab.mr.react.v1"](
        {
            "request_id": "r-1",
            "operation": "confirm",
            "mr_url": mr_url,
            "emoji": "thumbsup",
            "preview_token": react_preview["draft"]["preview_token"],
            "content_hash": react_preview["draft"]["content_hash"],
        },
        CTX,
    )
    assert react_res["status"] == "executed"
    assert react_res["receipt"]["status"] == "ok"
    assert react_res["receipt"]["award_id"] == 888

    # Concurrent in-flight request_id reservation prevents duplicate HTTP POST
    import asyncio

    entered = asyncio.Event()
    release = asyncio.Event()
    fail_comment = True
    gated_posts = 0

    class _GatedGitLabHttp(GitLabHttp):
        async def post_json(
            self, route: str, payload: dict[str, object]
        ) -> dict[str, object]:
            nonlocal gated_posts
            gated_posts += 1
            entered.set()
            await release.wait()
            if fail_comment:
                raise _service_error_snap()
            return {"id": 999}

    def _service_error_snap():
        from serafima_gitlab.domain.ports import SnapshotError

        return SnapshotError("gitlab_unavailable")

    @asynccontextmanager
    async def gated_op(selected=None):
        cfg = plugin._config
        from dataclasses import replace as dc_replace

        cfg = dc_replace(cfg, base_url="https://git.example")
        reader = GitLabSnapshotReader(
            cfg,
            tmp_path / "state-actions",
            http=_GatedGitLabHttp(cfg, token="test-gitlab-token-1"),
        )
        try:
            yield cfg, reader
        finally:
            await reader.close()

    plugin._operation = gated_op  # type: ignore[method-assign]
    race_preview = await plugin.provides["gitlab.mr.comment.v1"](
        {
            "request_id": "c-race-p",
            "operation": "preview",
            "mr_url": mr_url,
            "body": "Hi",
        },
        CTX,
    )
    race_tok = race_preview["draft"]["preview_token"]
    race_hash = race_preview["draft"]["content_hash"]
    task = asyncio.create_task(
        plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "c-race",
                "operation": "confirm",
                "mr_url": mr_url,
                "body": "Hi",
                "preview_token": race_tok,
                "content_hash": race_hash,
            },
            CTX,
        )
    )
    await asyncio.wait_for(entered.wait(), 2)
    with pytest.raises(ServiceError) as in_flight:
        await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "c-race",
                "operation": "confirm",
                "mr_url": mr_url,
                "body": "Hi",
                "preview_token": race_tok,
                "content_hash": race_hash,
            },
            CTX,
        )
    assert in_flight.value.code == "in_progress"
    assert (
        await plugin.provides["gitlab.mr.action.request.v1"](
            {"request_id": "c-race"}, CTX
        )
    ) == {"found": False, "receipt": None}
    release.set()
    with pytest.raises(ServiceError):
        await task
    assert gated_posts == 1

    fail_comment = False
    ok = await plugin.provides["gitlab.mr.comment.v1"](
        {
            "request_id": "c-race",
            "operation": "confirm",
            "mr_url": mr_url,
            "body": "Hi",
            "preview_token": race_tok,
            "content_hash": race_hash,
        },
        CTX,
    )
    assert ok["receipt"]["note_id"] == 999
    assert gated_posts == 2
    assert len(posted) == 2

    with pytest.raises(ServiceError):
        await plugin.provides["gitlab.mr.react.v1"](
            {
                "request_id": "r-2",
                "operation": "preview",
                "mr_url": mr_url,
                "emoji": "skull",
            },
            CTX,
        )


@pytest.mark.asyncio
async def test_assistant_gitlab_action_gate_rewrite_auto_escalation_and_memory_ledger(
    tmp_path, monkeypatch
) -> None:
    from contextlib import asynccontextmanager
    from dataclasses import replace as dc_replace
    import httpx
    from serafima_gitlab.infrastructure.http import GitLabHttp
    from serafima_gitlab.infrastructure.reader import GitLabSnapshotReader
    from serafima_gitlab.managed import (
        create_assistant_with_jira_and_memory,
        create_assistant_with_memory,
    )

    conn_dir = tmp_path / "conn-ag"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_GITLAB_AG_DIR", str(conn_dir))

    posted: list[tuple[str, str, dict]] = []
    ledger_units: list[dict] = []
    fail_ledger = False
    model_replies: list[str] = [
        # Auto round 1: revise
        json.dumps(
            {
                "verdict": "revise",
                "issues": ["Убери упоминание внутреннего тикета"],
                "ambiguous": False,
                "revised_body": "Черновик после 1-го раунда",
                "reason": "Риск раскрытия",
            }
        ),
        # Auto round 2: revise
        json.dumps(
            {
                "verdict": "revise",
                "issues": ["Осталась неоднозначность по дедлайну"],
                "ambiguous": False,
                "revised_body": "Черновик после 2-го раунда",
                "reason": "Нужна проверка человеком",
            }
        ),
        # Auto pass 3: still risky -> escalate
        json.dumps(
            {
                "verdict": "escalate",
                "issues": ["Сохраняется риск"],
                "ambiguous": False,
                "revised_body": None,
                "reason": "Эскалация после 2 раундов критика",
            }
        ),
        # User one-line rewrite
        json.dumps({"body": "Короткий безопасный комментарий по SIG-1692."}),
    ]

    async def fake_call(alias: str, payload: dict, context=None):
        if alias == "company_context":
            return {
                "blocks": [
                    {"source_ref": "rule:r-1", "text": "Не раскрывай внутренние тикеты"}
                ],
                "applied_rule_ids": ["r-1"],
            }
        if alias == "review_model":
            return {
                "message": {
                    "role": "assistant",
                    "content": model_replies.pop(0),
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }
        if alias == "memory_append":
            if fail_ledger:
                raise ServiceError("unavailable", "ledger down", {})
            ledger_units.append(payload)
            return {
                "unit": {
                    "seq": len(ledger_units),
                    "unit_id": f"u-{len(ledger_units)}",
                    "unit_type": payload["unit_type"],
                    "occurred_at": 1,
                    "observed_at": 1,
                    "valid_until": None,
                    "trust_tier": payload["trust_tier"],
                    "content_role": payload["content_role"],
                    "source_system": payload["source_system"],
                    "source_uri": payload["source_uri"],
                    "external_id": payload["external_id"],
                    "author_id": None,
                    "idempotency_key": payload["idempotency_key"],
                    "content_hash": "a" * 64,
                    "target_unit_id": None,
                    "supersedes_key": payload.get("supersedes_key"),
                    "entity_refs": payload.get("entity_refs", []),
                    "provenance": payload.get("provenance", {}),
                    "body_raw": payload["body_raw"],
                },
                "deduplicated": False,
            }
        return {"status": "ok"}

    env = SimpleNamespace(
        state_dir=tmp_path / "state-ag",
        instance_id="gitlab",
        call=fake_call,
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.0",
            "serafima_gitlab",
            "editable",
            "c" * 64,
            None,
        ),
    )
    plugin = create_assistant_with_memory(
        {
            "connection_dir_env": "TEST_GITLAB_AG_DIR",
            "action_gate": {
                "default_mode": "confirm",
                "max_critic_rounds": 2,
                "projects": {
                    "sample-web": {
                        "default_mode": "auto",
                        "actions": {"mr_react": "direct"},
                    }
                },
            },
        },
        env,
    )
    assert "memory_append" in plugin.requires
    with_jira_mem = create_assistant_with_jira_and_memory(
        {"connection_dir_env": "TEST_GITLAB_AG_DIR"}, env
    )
    assert {"issue_context", "memory_append"} <= set(with_jira_mem.requires)

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append((request.method, request.url.path, json.loads(request.read())))
        return httpx.Response(201, json={"id": 500 + len(posted)})

    @asynccontextmanager
    async def mock_op(selected=None):
        cfg = dc_replace(plugin._config, base_url="https://git.example")
        http = GitLabHttp(
            cfg, token="test-gitlab-token-1", transport=httpx.MockTransport(handler)
        )
        reader = GitLabSnapshotReader(cfg, tmp_path / "state-ag", http=http)
        try:
            yield cfg, reader
        finally:
            await reader.close()

    plugin._operation = mock_op  # type: ignore[method-assign]
    await plugin.open()
    try:
        mr_url = "https://git.example/team/sample-web/-/merge_requests/42"
        # Auto mode runs 2 rewrite rounds and escalates to confirm
        esc = await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "ag-auto-1",
                "operation": "preview",
                "mr_url": mr_url,
                "body": "Черновик с внутренним тикетом",
            },
            CTX,
        )
        assert esc["status"] == "escalated"
        assert esc["policy_mode"] == "auto"
        assert esc["critic"]["rounds"] == 2
        assert esc["critic"]["verdict"] == "escalate"
        assert esc["critic"]["applied_rule_ids"] == ["r-1"]
        assert posted == []

        # User applies one-line rewrite -> new preview_token
        rewritten = await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "ag-rw-1",
                "operation": "rewrite",
                "mr_url": mr_url,
                "preview_token": esc["draft"]["preview_token"],
                "rewrite_instruction": "короче и нейтрально",
            },
            CTX,
        )
        assert rewritten["status"] == "preview"
        assert rewritten["draft"]["revision"] == 2
        assert (
            rewritten["draft"]["preview_text"]
            == "Короткий безопасный комментарий по SIG-1692."
        )

        # Confirming rewritten draft posts comment and writes to memory-ledger
        done = await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "ag-confirm-1",
                "operation": "confirm",
                "mr_url": mr_url,
                "preview_token": rewritten["draft"]["preview_token"],
                "content_hash": rewritten["draft"]["content_hash"],
            },
            CTX,
        )
        assert done["status"] == "executed"
        assert len(posted) == 1
        assert posted[0][2] == {"body": "Короткий безопасный комментарий по SIG-1692."}
        assert len(ledger_units) == 1
        assert ledger_units[0]["source_system"] == "gitlab"
        assert ledger_units[0]["trust_tier"] == "user_explicit"
        assert ledger_units[0]["provenance"]["scope"] == "project:sample-web"
        assert any(
            ref["type"] == "issue" and ref["id"] == "SIG-1692"
            for ref in ledger_units[0]["entity_refs"]
        )

        # Direct mode executes mr_react immediately without preview_token
        direct_res = await plugin.provides["gitlab.mr.react.v1"](
            {
                "request_id": "ag-dir-1",
                "mr_url": mr_url,
                "emoji": "thumbsup",
            },
            CTX,
        )
        assert direct_res["status"] == "executed"
        assert direct_res["policy_mode"] == "direct"
        assert len(ledger_units) == 2
        assert ledger_units[1]["trust_tier"] == "system_of_record"

        # Completed MR review records into memory-ledger
        await plugin._watcher._record_review_memory(
            {
                "mr_iid": 42,
                "mr_url": mr_url,
                "project": PROJECT,
            },
            {
                "report_id": "rep-42",
                "title": "Fix lock timeout",
                "assessment": "Нужны правки",
                "revision": PIN,
                "findings": [{"severity": "P1", "title": "Отсутствует таймаут"}],
                "linked_issues": [{"issue_key": "SIG-1692"}],
            },
            "reviewed",
            CTX,
        )
        assert len(ledger_units) == 3
        assert ledger_units[2]["provenance"]["kind"] == "mr_review"
        assert ledger_units[2]["supersedes_key"] == "gitlab:review:17:42"

        # Feedback-loop guard: serafima:recall: content must be skipped, never laundered
        recall_preview = await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "ag-recall-p",
                "operation": "preview",
                "mr_url": "https://git.example/team/other-repo/-/merge_requests/9",
                "body": "Ответ с маркером serafima:recall:engine_a:seq=7",
            },
            CTX,
        )
        await plugin.provides["gitlab.mr.comment.v1"](
            {
                "request_id": "ag-recall-c",
                "operation": "confirm",
                "mr_url": "https://git.example/team/other-repo/-/merge_requests/9",
                "preview_token": recall_preview["draft"]["preview_token"],
                "content_hash": recall_preview["draft"]["content_hash"],
            },
            CTX,
        )
        await plugin._watcher._record_review_memory(
            {"mr_iid": 42, "mr_url": mr_url, "project": PROJECT},
            {
                "report_id": "rep-recall",
                "title": "MR with serafima:recall:engine_a:seq=8",
                "assessment": "OK",
                "findings": [],
            },
            "reviewed",
            CTX,
        )
        assert len(ledger_units) == 3

        # Ledger unavailability must NOT fail main write or review flow
        fail_ledger = True
        direct_res2 = await plugin.provides["gitlab.mr.react.v1"](
            {
                "request_id": "ag-dir-2",
                "mr_url": mr_url,
                "emoji": "eyes",
            },
            CTX,
        )
        assert direct_res2["status"] == "executed"
        await plugin._watcher._record_review_memory(
            {"mr_iid": 42, "mr_url": mr_url, "project": PROJECT},
            {"report_id": "rep-43", "title": "Fix", "assessment": "OK", "findings": []},
            "reviewed",
            CTX,
        )
    finally:
        await plugin.close()
