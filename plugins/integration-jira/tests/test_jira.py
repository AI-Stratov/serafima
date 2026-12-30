"""Unit and contract tests for serafima-integration-jira."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from serafima_plugin_api import CallContext, ConfigError, PackageIdentity, ServiceError

from serafima_jira.connection import ManagedJiraConnectionStore
from serafima_jira.contracts import JiraConfig, extract_issue_keys, parse_config
from serafima_jira.http_client import JiraHttpClient
from serafima_jira.plugin import create, create_assistant
from serafima_jira.service import JiraService
from serafima_jira.store import JiraStore

OWNER = PackageIdentity(
    "serafima-integration-jira",
    "0.1.0",
    "serafima_jira",
    "editable",
    "d" * 64,
    None,
)


def _issue_payload(
    key: str = "SIG-1692",
    *,
    priority: str = "Blocker",
    status: str = "In Progress",
    labels: list[str] | None = None,
    updated: str | None = None,
    description: str = "Проверить миграцию users",
) -> dict:
    return {
        "key": key,
        "fields": {
            "project": {"key": key.split("-", 1)[0]},
            "summary": f"Задача {key}",
            "status": {"name": status},
            "priority": {"name": priority},
            "issuetype": {"name": "Task"},
            "assignee": {"displayName": "Иван Петров"},
            "reporter": {"displayName": "Андрей"},
            "labels": labels or [],
            "components": [{"name": "backend"}],
            "updated": updated or datetime.now(UTC).isoformat(),
            "description": description,
            "comment": {
                "comments": [
                    {
                        "author": {"displayName": "Ревьюер"},
                        "created": "2026-11-26T10:00:00Z",
                        "body": "Первый комментарий",
                    },
                    {
                        "author": {"displayName": "Лид"},
                        "created": "2026-11-26T12:00:00Z",
                        "body": "Второй комментарий",
                    },
                ]
            },
        },
    }


def test_extract_issue_keys_and_config_validation() -> None:
    assert extract_issue_keys(
        "fix(SIG-1692): UTF-8 SHA-256 CVE-2026-1234 HTTP-2 migration with CORE-42 and SIG-1692 and EXTRA-9"
    ) == ("SIG-1692", "CORE-42")
    assert extract_issue_keys("UTF-8 SHA-1 RFC-9110 PEP-440 ISO-8601") == ()

    cfg = parse_config(
        {"base_url": "https://jira.example.com/", "token_env": "JIRA_PAT"}
    )
    assert cfg.base_url == "https://jira.example.com"
    assert cfg.poll_interval_seconds == 0

    with pytest.raises(ConfigError):
        parse_config({"base_url": "ftp://jira.example.com", "token_env": "JIRA_PAT"})
    with pytest.raises(ConfigError):
        parse_config(
            {
                "base_url": "https://jira.example.com",
                "token_env": "JIRA_PAT",
                "poll_interval_seconds": 15,
            }
        )
    with pytest.raises(ConfigError):
        parse_config({"base_url": "http://jira.example.com", "token_env": "JIRA_PAT"})
    local_cfg = parse_config(
        {"base_url": "http://127.0.0.1:8080/", "token_env": "JIRA_PAT"}
    )
    assert local_cfg.base_url == "http://127.0.0.1:8080"
    assert (
        parse_config(
            {"base_url": "http://localhost:8080", "token_env": "JIRA_PAT"}
        ).base_url
        == "http://localhost:8080"
    )


@pytest.mark.asyncio
async def test_http_client_get_only_truncation_and_error_mapping() -> None:
    seen_requests: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (
                request.method,
                request.url.path,
                request.headers.get("authorization"),
            )
        )
        if request.url.path.endswith("/SIG-401"):
            return httpx.Response(401, json={"error": "bad token"})
        if request.url.path.endswith("/SIG-404"):
            return httpx.Response(404, json={"error": "missing"})
        if request.url.path.endswith("/SIG-BIG"):
            return httpx.Response(200, content=b"x" * 6000)
        if request.url.path.endswith("/SIG-STREAM-BIG"):

            class _BigStream(httpx.AsyncByteStream):
                async def __aiter__(self):
                    for _ in range(10):
                        yield b"y" * 600

            return httpx.Response(200, stream=_BigStream())
        return httpx.Response(
            200,
            json=_issue_payload(
                "SIG-1692",
                description="A" * 160,
            ),
        )

    cfg = JiraConfig(
        base_url="https://jira.example.com",
        token_env="JIRA_PAT",
        max_description_chars=120,
        max_comments_per_issue=1,
        max_comment_chars=60,
        max_response_bytes=4096,
    )
    client = JiraHttpClient(
        cfg,
        "secret-pat-value",
        transport=httpx.MockTransport(handler),
    )
    await client.open()
    try:
        issue = await client.get_issue("SIG-1692")
        assert issue["issue_key"] == "SIG-1692"
        assert issue["browse_url"] == "https://jira.example.com/browse/SIG-1692"
        assert len(issue["description"]) == 120
        assert issue["description"].endswith("...")
        assert len(issue["comments"]) == 1
        assert issue["comments"][0]["body"] == "Второй комментарий"
        assert seen_requests[0] == (
            "GET",
            "/rest/api/2/issue/SIG-1692",
            "Bearer secret-pat-value",
        )

        with pytest.raises(ServiceError) as auth_err:
            await client.get_issue("SIG-401")
        assert auth_err.value.code == "jira_auth_failed"
        assert "secret-pat-value" not in auth_err.value.message

        with pytest.raises(ServiceError) as nf_err:
            await client.get_issue("SIG-404")
        assert nf_err.value.code == "jira_not_found"

        with pytest.raises(ServiceError) as big_err:
            await client.get_issue("SIG-BIG")
        assert big_err.value.code == "jira_response_too_large"

        with pytest.raises(ServiceError) as stream_big_err:
            await client.get_issue("SIG-STREAM-BIG")
        assert stream_big_err.value.code == "jira_response_too_large"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_resolve_context_handles_partial_404_and_char_budget(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/MISSING-1"):
            return httpx.Response(404, json={})
        if request.url.path.endswith("/SIG-1"):
            return httpx.Response(
                200, json=_issue_payload("SIG-1", description="Краткое описание")
            )
        return httpx.Response(200, json=_issue_payload("SIG-2", description="D" * 500))

    cfg = JiraConfig(base_url="https://jira.example.com", token_env="JIRA_PAT")
    client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(handler))
    store = JiraStore(tmp_path / "state")
    store.open()
    await client.open()
    try:
        service = JiraService(cfg, client, store)
        ok_res = await service.resolve_context(
            {"text": "MR по MISSING-1 и SIG-1", "max_chars": 4000}
        )
        assert ok_res["issue_keys"] == ["SIG-1"]
        assert len(ok_res["issues"]) == 1
        assert ok_res["truncated"] is False

        tight_res = await service.resolve_context(
            {"text": "SIG-1 и SIG-2", "max_chars": 650}
        )
        assert tight_res["issue_keys"] == ["SIG-1"]
        assert tight_res["truncated"] is True
    finally:
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_poll_once_urgency_dedupe_and_tolerates_suggestions_error(
    tmp_path,
) -> None:
    stale_updated = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    issues_resp = {
        "issues": [
            _issue_payload("SIG-1", priority="Blocker", status="In Progress"),
            _issue_payload(
                "SIG-2",
                priority="Medium",
                status="In Review",
                updated=stale_updated,
            ),
            _issue_payload("SIG-3", priority="Low", status="Backlog"),
            _issue_payload("SIG-4", priority="Blocker", status="Done"),
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=issues_resp)

    cfg = JiraConfig(
        base_url="https://jira.example.com",
        token_env="JIRA_PAT",
        poll_jql="assignee = currentUser() ORDER BY updated DESC",
    )
    client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(handler))
    store = JiraStore(tmp_path / "state")
    store.open()
    await client.open()

    published: list[dict] = []
    tasks: list[dict] = []
    fail_publish = False

    async def fake_publish(payload, context=None):
        if fail_publish:
            raise ServiceError("unavailable", "suggestions down", {})
        published.append(payload)
        return {"card": payload}

    async def fake_task(payload, context=None):
        tasks.append(payload)
        return {}

    try:
        service = JiraService(
            cfg,
            client,
            store,
            suggestions_publish=fake_publish,
            suggestions_task=fake_task,
        )
        summary = await service.poll_once(
            {"request_id": "req-1"}, CallContext("r", "c", None)
        )
        assert summary == {"polled": 4, "published": 3, "skipped_done": 1}
        assert [t["action"] for t in tasks] == ["start", "finish"]
        assert [c["dedupe_key"] for c in published] == [
            "jira:SIG-1",
            "jira:SIG-2",
            "jira:SIG-3",
        ]
        assert [c["urgency"] for c in published] == [
            "urgent",
            "normal",
            "silent_status",
        ]
        assert published[0]["source_kind"] == "jira"
        assert (
            published[0]["actions"][0]["url"] == "https://jira.example.com/browse/SIG-1"
        )

        replay = await service.poll_once(
            {"request_id": "req-1"}, CallContext("r", "c", None)
        )
        assert replay == summary
        assert len(published) == 3

        fail_publish = True
        degraded = await service.poll_once(
            {"request_id": "req-2"}, CallContext("r", "c", None)
        )
        assert degraded == {"polled": 4, "published": 0, "skipped_done": 1}
        assert service.status({})["last_error"] == "jira_publish_failed"
        fail_publish = False
        recovered = await service.poll_once({"request_id": "req-2"}, None)
        assert recovered["published"] == 3
        assert service.status({})["last_error"] is None
    finally:
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_plugin_lifecycle_without_token_and_tools_surface(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.delenv("TEST_MISSING_JIRA_TOKEN", raising=False)
    env = SimpleNamespace(state_dir=tmp_path / "state", artifact=OWNER)
    plugin = create(
        {
            "base_url": "https://jira.example.com",
            "token_env": "TEST_MISSING_JIRA_TOKEN",
        },
        env,
    )
    await plugin.open()
    try:
        st_no_tok = await plugin.provides["jira.connection.status.v1"](
            {}, CallContext("r", "c", None)
        )
        assert st_no_tok["configured"] is False
        assert st_no_tok["token_configured"] is False
        tools = await plugin.provides["tools.list.v1"](
            {"invocation_context": {}}, CallContext("r", "c", None)
        )
        assert [t["name"] for t in tools["tools"]] == ["jira_issue_get", "jira_search"]

        err_res = await plugin.provides["tools.call.v1"](
            {
                "name": "jira_issue_get",
                "arguments": {"issue_key": "SIG-1"},
                "tool_call_id": "tc-1",
                "invocation_context": {},
            },
            CallContext("r", "c", None),
        )
        assert err_res["status"] == "error"
        assert err_res["code"] == "jira_not_configured"

        unknown = await plugin.provides["tools.call.v1"](
            {
                "name": "jira_create_issue",
                "arguments": {},
                "tool_call_id": "tc-2",
                "invocation_context": {},
            },
            CallContext("r", "c", None),
        )
        assert unknown["code"] == "unknown_tool"
    finally:
        await plugin.close()

    assistant_plugin = create_assistant(
        {
            "base_url": "https://jira.example.com",
            "token_env": "TEST_MISSING_JIRA_TOKEN",
        },
        SimpleNamespace(state_dir=tmp_path / "assistant-state", artifact=OWNER),
    )
    assert set(assistant_plugin.requires) == {
        "suggestions_publish",
        "suggestions_task",
        "suggestions_resolve",
        "suggestions_reconcile",
    }


@pytest.mark.asyncio
async def test_managed_jira_connection_settings_token_check_and_poll(
    tmp_path, monkeypatch
) -> None:
    conn_dir = tmp_path / "jira-conn"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_JIRA_CONN_DIR", str(conn_dir))

    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("authorization"))
        if request.url.path == "/rest/api/2/myself":
            if request.headers.get("authorization") != "Bearer pat-secret-1":
                return httpx.Response(401, json={})
            return httpx.Response(200, json={"displayName": "Андрей"})
        if request.url.path == "/rest/api/2/search":
            return httpx.Response(
                200,
                json={"issues": [_issue_payload("SIG-77", priority="Critical")]},
            )
        return httpx.Response(404, json={})

    cfg = parse_config({"connection_dir_env": "TEST_JIRA_CONN_DIR"})
    conn_store = ManagedJiraConnectionStore(conn_dir)
    store = JiraStore(tmp_path / "state")
    store.open()
    client = JiraHttpClient(cfg, None, transport=httpx.MockTransport(handler))
    await client.open()
    published: list[dict] = []

    async def fake_publish(payload, context=None):
        published.append(payload)
        return {"card": payload}

    try:
        service = JiraService(
            cfg,
            client,
            store,
            connection_store=conn_store,
            suggestions_publish=fake_publish,
        )
        assert service.connection_status({}) == {
            "managed": True,
            "configured": False,
            "token_configured": False,
            "base_url": None,
            "ca_file": None,
            "poll_jql": "",
            "poll_interval_seconds": 0,
            "token_revision": "j1",
            "settings_revision": "s1",
        }
        with pytest.raises(ServiceError) as not_cfg:
            await service.check_connection({})
        assert not_cfg.value.code == "jira_not_configured"

        s_receipt = service.update_settings(
            {
                "request_id": "set-1",
                "expected_resource_revision": "s1",
                "base_url": "https://jira.corp.local/",
                "poll_jql": "project = SIG",
                "poll_interval_seconds": 300,
                "ca_file": "",
            }
        )
        assert s_receipt["resource_revision"] == "s2"
        assert s_receipt["base_url"] == "https://jira.corp.local"
        assert (
            service.lookup_settings_request({"request_id": "set-1"})["status"] == "done"
        )

        cap = "a" * 64
        t_receipt = conn_store.mutate_token(
            instance_id="jira",
            capability_sha256=cap,
            request_id="tok-1",
            expected_revision="j1",
            operation="replace",
            secret="pat-secret-1",
        )
        assert t_receipt == {
            "instance_id": "jira",
            "capability_sha256": cap,
            "request_id": "tok-1",
            "operation": "replace",
            "resource_revision": "j2",
            "configured": True,
            "changed": True,
        }
        assert (
            conn_store.mutate_token(
                instance_id="jira",
                capability_sha256=cap,
                request_id="tok-1",
                expected_revision="j1",
                operation="replace",
                secret="pat-secret-1",
            )
            == t_receipt
        )
        with pytest.raises(ServiceError) as conflict:
            conn_store.mutate_token(
                instance_id="jira",
                capability_sha256=cap,
                request_id="tok-1",
                expected_revision="j1",
                operation="replace",
                secret="other-secret",
            )
        assert conflict.value.code == "request_id_conflict"
        with pytest.raises(ServiceError) as stale:
            conn_store.mutate_token(
                instance_id="jira",
                capability_sha256=cap,
                request_id="tok-2",
                expected_revision="j1",
                operation="replace",
                secret="pat-secret-1",
            )
        assert stale.value.code == "stale_revision"

        check = await service.check_connection({})
        assert check == {
            "ok": True,
            "account": "Андрей",
            "base_url": "https://jira.corp.local",
        }
        poll = await service.poll_once({"request_id": "poll-m1"}, None)
        assert poll == {"polled": 1, "published": 1, "skipped_done": 0}
        assert published[0]["dedupe_key"] == "jira:SIG-77"
        assert seen_auth == ["Bearer pat-secret-1", "Bearer pat-secret-1"]

        rm_receipt = conn_store.mutate_token(
            instance_id="jira",
            capability_sha256=cap,
            request_id="tok-rm-1",
            expected_revision="j2",
            operation="remove",
            secret=None,
        )
        assert rm_receipt["configured"] is False
        assert service.connection_status({})["token_configured"] is False
    finally:
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_russian_priorities_done_status_and_markup_cleanup(tmp_path) -> None:
    issues_resp = {
        "issues": [
            _issue_payload(
                "SIG-201",
                priority="Критический",
                status="В работе",
                description="h2. План\nСм. [отчёт|https://example.com] и {code:sql}SELECT 1;{code}",
            ),
            _issue_payload("SIG-202", priority="Высокий", status="В ревью"),
            _issue_payload("SIG-203", priority="Критический", status="Выполнено"),
        ]
    }
    cfg = JiraConfig(
        base_url="https://jira.example.com",
        token_env="JIRA_PAT",
        poll_jql="assignee = currentUser()",
    )
    client = JiraHttpClient(
        cfg,
        "tok",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json=issues_resp)
        ),
    )
    store = JiraStore(tmp_path / "state")
    store.open()
    await client.open()
    published: list[dict] = []
    resolved: list[dict] = []

    async def fake_publish(payload, context=None):
        published.append(payload)
        return {"card": payload}

    async def fake_resolve(payload, context=None):
        resolved.append(payload)
        return {"closed": 1}

    try:
        service = JiraService(
            cfg,
            client,
            store,
            suggestions_publish=fake_publish,
            suggestions_resolve=fake_resolve,
        )
        res = await service.poll_once({"request_id": "ru-1"}, None)
        assert res == {"polled": 3, "published": 2, "skipped_done": 1}
        assert resolved == [{"dedupe_key": "jira:SIG-203", "state": "acted"}]
        assert [item["urgency"] for item in published] == ["urgent", "normal"]
        assert "отчёт" in published[0]["summary"]
        assert "[код]" in published[0]["summary"]
        assert "h2." not in published[0]["summary"]

        stale_ts = (datetime.now(UTC) - timedelta(days=5)).isoformat()
        fresh_ts = datetime.now(UTC).isoformat()
        stale_cfg = JiraConfig(
            base_url="https://jira.example.com",
            token_env="JIRA_PAT",
            poll_jql="assignee = currentUser()",
        )
        rev_keys: list[str] = []

        class _SeqTransport(httpx.AsyncBaseTransport):
            def __init__(self) -> None:
                self.calls = 0

            async def handle_async_request(
                self, request: httpx.Request
            ) -> httpx.Response:
                self.calls += 1
                updated = fresh_ts if self.calls == 1 else stale_ts
                return httpx.Response(
                    200,
                    json={
                        "issues": [
                            _issue_payload(
                                "SIG-301", priority="Medium", updated=updated
                            )
                        ]
                    },
                )

        seq_client = JiraHttpClient(stale_cfg, "tok", transport=_SeqTransport())
        seq_store = JiraStore(tmp_path / "seq-state")
        seq_store.open()
        await seq_client.open()
        try:

            async def cap_publish(payload, context=None):
                rev_keys.append(payload["revision_key"])
                return {"card": payload}

            seq_svc = JiraService(
                stale_cfg, seq_client, seq_store, suggestions_publish=cap_publish
            )
            await seq_svc.poll_once({"request_id": "seq-1"}, None)
            await seq_svc.poll_once({"request_id": "seq-2"}, None)
            assert len(rev_keys) == 2 and rev_keys[0] != rev_keys[1]
        finally:
            await seq_client.close()
            seq_store.close()

        bad_ca_cfg = JiraConfig(
            base_url="https://jira.example.com",
            token_env="JIRA_PAT",
            ca_file=str(tmp_path / "missing-ca.pem"),
        )
        bad_ca_client = JiraHttpClient(bad_ca_cfg, "tok")
        await bad_ca_client.open()
        try:
            with pytest.raises(ServiceError) as tls_err:
                await bad_ca_client.check_connection()
            assert tls_err.value.code == "jira_tls_config"
        finally:
            await bad_ca_client.close()
    finally:
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_jira_reconcile_skips_when_truncated_and_confirmed_comment(
    tmp_path,
) -> None:
    posted_comments: list[bytes] = []
    search_issues = [_issue_payload("SIG-10", priority="Blocker", status="In Progress")]

    def handler(request: httpx.Request) -> httpx.Response:
        if (
            request.method == "POST"
            and request.url.path == "/rest/api/2/issue/SIG-10/comment"
        ):
            posted_comments.append(request.read())
            return httpx.Response(201, json={"id": "c-101"})
        if request.url.path == "/rest/api/2/search":
            return httpx.Response(
                200,
                json={
                    "total": 1 if len(search_issues) == 1 else 3,
                    "issues": search_issues,
                },
            )
        return httpx.Response(404, json={})

    cfg = JiraConfig(
        base_url="https://jira.example.com",
        token_env="JIRA_PAT",
        poll_jql="resolution = Unresolved",
        max_issues_per_poll=2,
    )
    client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(handler))
    store = JiraStore(tmp_path / "state")
    store.open()
    await client.open()
    reconcile_calls: list[dict] = []

    async def fake_publish(payload, context=None):
        return {"card": payload}

    async def fake_reconcile(payload, context=None):
        reconcile_calls.append(payload)
        return {"closed": 1}

    try:
        service = JiraService(
            cfg,
            client,
            store,
            suggestions_publish=fake_publish,
            suggestions_reconcile=fake_reconcile,
        )
        res1 = await service.poll_once({"request_id": "rec-1"}, None)
        assert res1["reconciled"] == 1
        assert reconcile_calls[-1]["active_dedupe_keys"] == ["jira:SIG-10"]

        search_issues.append(
            _issue_payload("SIG-11", priority="Blocker", status="In Progress")
        )
        res2 = await service.poll_once({"request_id": "rec-2"}, None)
        assert res2.get("reconciled", 0) == 0
        assert len(reconcile_calls) == 1

        for bare_flag in (False, True):
            with pytest.raises(ServiceError) as conf_err:
                await service.add_comment(
                    {
                        "request_id": f"cmd-bare-{bare_flag}",
                        "issue_key": "SIG-10",
                        "body": "Взял в работу",
                        "confirmed": bare_flag,
                    }
                )
            assert conf_err.value.code == "confirmation_required"
        assert posted_comments == []

        preview = await service.add_comment(
            {
                "request_id": "cmd-p-1",
                "operation": "preview",
                "issue_key": "SIG-10",
                "body": "Взял в работу",
            }
        )
        assert preview["status"] == "preview"
        tok = preview["draft"]["preview_token"]
        content_hash = preview["draft"]["content_hash"]

        with pytest.raises(ServiceError) as tamper_err:
            await service.add_comment(
                {
                    "request_id": "cmd-tamper",
                    "operation": "confirm",
                    "issue_key": "SIG-10",
                    "body": "Подменённый комментарий",
                    "preview_token": tok,
                    "content_hash": content_hash,
                }
            )
        assert tamper_err.value.code == "content_hash_mismatch"
        assert posted_comments == []

        c_ok = await service.add_comment(
            {
                "request_id": "cmd-c-1",
                "operation": "confirm",
                "issue_key": "SIG-10",
                "body": "Взял в работу",
                "preview_token": tok,
                "content_hash": content_hash,
            }
        )
        assert c_ok["status"] == "executed"
        assert c_ok["receipt"]["status"] == "ok"
        assert c_ok["receipt"]["comment_id"] == "c-101"
        assert len(posted_comments) == 1

        c_replay = await service.add_comment(
            {
                "request_id": "cmd-c-1",
                "operation": "confirm",
                "issue_key": "SIG-10",
                "body": "Взял в работу",
                "preview_token": tok,
                "content_hash": content_hash,
            }
        )
        assert c_replay == c_ok
        assert len(posted_comments) == 1

        preview_other = await service.add_comment(
            {
                "request_id": "cmd-p-other",
                "operation": "preview",
                "issue_key": "SIG-10",
                "body": "Другой текст",
            }
        )
        with pytest.raises(ServiceError) as conflict_err:
            await service.add_comment(
                {
                    "request_id": "cmd-c-1",
                    "operation": "confirm",
                    "issue_key": "SIG-10",
                    "body": "Другой текст",
                    "preview_token": preview_other["draft"]["preview_token"],
                    "content_hash": preview_other["draft"]["content_hash"],
                }
            )
        assert conflict_err.value.code == "request_id_conflict"
    finally:
        service.close_action_gate()
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_jira_comment_atomic_pending_reservation_and_poll_namespace(
    tmp_path, monkeypatch
) -> None:
    import asyncio

    entered = asyncio.Event()
    release = asyncio.Event()
    fail_post = False
    post_count = 0

    class _GatedTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal post_count
            if request.url.path == "/rest/api/2/search":
                return httpx.Response(200, json={"issues": []})
            if request.method == "POST" and request.url.path.endswith("/comment"):
                post_count += 1
                entered.set()
                await release.wait()
                if fail_post:
                    return httpx.Response(403, json={})
                return httpx.Response(201, json={"id": f"c-{post_count}"})
            return httpx.Response(404, json={})

    conn_dir = tmp_path / "jira-conn-https"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_JIRA_HTTPS_DIR", str(conn_dir))
    conn_store = ManagedJiraConnectionStore(conn_dir)
    with pytest.raises(ServiceError) as http_err:
        conn_store.update_settings(
            {
                "request_id": "bad-http",
                "expected_resource_revision": "s1",
                "base_url": "http://jira.corp.local",
                "poll_jql": "",
            }
        )
    assert http_err.value.code == "bad_request"

    cfg = JiraConfig(
        base_url="http://127.0.0.1:8080",
        token_env="JIRA_PAT",
        poll_jql="project = SIG",
    )
    client = JiraHttpClient(cfg, "tok", transport=_GatedTransport())
    store = JiraStore(tmp_path / "state-race")
    store.open()
    await client.open()
    try:
        service = JiraService(cfg, client, store)
        # Same request_id in poll_once and add_comment must not collide
        poll_res = await service.poll_once({"request_id": "shared-id"}, None)
        assert poll_res == {"polled": 0, "published": 0, "skipped_done": 0}

        fail_post = True
        race_preview = await service.add_comment(
            {
                "request_id": "shared-p",
                "operation": "preview",
                "issue_key": "SIG-10",
                "body": "Первый вариант",
            }
        )
        race_tok = race_preview["draft"]["preview_token"]
        race_hash = race_preview["draft"]["content_hash"]
        task = asyncio.create_task(
            service.add_comment(
                {
                    "request_id": "shared-id",
                    "operation": "confirm",
                    "issue_key": "SIG-10",
                    "body": "Первый вариант",
                    "preview_token": race_tok,
                    "content_hash": race_hash,
                }
            )
        )
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(ServiceError) as in_flight:
            await service.add_comment(
                {
                    "request_id": "shared-id",
                    "operation": "confirm",
                    "issue_key": "SIG-10",
                    "body": "Первый вариант",
                    "preview_token": race_tok,
                    "content_hash": race_hash,
                }
            )
        assert in_flight.value.code == "in_progress"
        assert service.lookup_request({"request_id": "shared-id"})["found"] is False

        release.set()
        with pytest.raises(ServiceError):
            await task
        assert post_count == 1

        # Pending lock was cleared after failure, so retry with same request_id succeeds
        fail_post = False
        ok = await service.add_comment(
            {
                "request_id": "shared-id",
                "operation": "confirm",
                "issue_key": "SIG-10",
                "body": "Первый вариант",
                "preview_token": race_tok,
                "content_hash": race_hash,
            }
        )
        assert ok["receipt"]["comment_id"] == "c-2"
        assert post_count == 2
        assert (
            service.lookup_request({"request_id": "shared-id"})["receipt"]["receipt"][
                "comment_id"
            ]
            == "c-2"
        )
    finally:
        service.close_action_gate()
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_jira_redirect_guard_client_rotation_and_crashed_pending_recovery(
    tmp_path,
) -> None:
    import asyncio
    import json
    import sqlite3

    entered = asyncio.Event()
    release = asyncio.Event()

    class _Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/SIG-302"):
                return httpx.Response(
                    302, headers={"location": "https://sso.example.com/login"}
                )
            if request.url.path.endswith("/SIG-SLOW"):
                entered.set()
                await release.wait()
                return httpx.Response(200, json=_issue_payload("SIG-SLOW"))
            return httpx.Response(200, json=_issue_payload("SIG-FAST"))

    cfg = JiraConfig(base_url="https://jira-a.example.com", token_env="JIRA_PAT")
    client = JiraHttpClient(cfg, "tok-a", transport=_Transport())
    await client.open()
    try:
        with pytest.raises(ServiceError) as redir:
            await client.get_issue("SIG-302")
        assert redir.value.code == "jira_auth_redirect"

        slow_task = asyncio.create_task(client.get_issue("SIG-SLOW"))
        await asyncio.wait_for(entered.wait(), 2)
        client.configure_runtime("https://jira-b.example.com", "tok-b", None)
        fast = await client.get_issue("SIG-FAST")
        assert fast["browse_url"] == "https://jira-b.example.com/browse/SIG-FAST"
        assert client._retired
        release.set()
        slow = await slow_task
        assert slow["browse_url"] == "https://jira-a.example.com/browse/SIG-SLOW"
        assert not client._retired
    finally:
        await client.close()

    state_dir = tmp_path / "crashed-jira"
    state_dir.mkdir()
    raw = sqlite3.connect(state_dir / "jira.sqlite3")
    raw.execute(
        "CREATE TABLE command_receipts (request_id TEXT PRIMARY KEY, response_json TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    raw.execute(
        "INSERT INTO command_receipts VALUES (?, ?, ?)",
        (
            "comment:crashed-1",
            json.dumps({"status": "pending", "fingerprint": "old"}),
            "2026-11-01T00:00:00Z",
        ),
    )
    raw.commit()
    raw.close()

    reopened = JiraStore(state_dir)
    reopened.open()
    try:
        assert reopened.lookup_entry("comment:crashed-1") == (False, None, None)
    finally:
        reopened.close()


@pytest.mark.asyncio
async def test_jira_plugin_run_recovers_when_token_arrives_after_settings(
    tmp_path, monkeypatch
) -> None:
    import asyncio
    import serafima_jira.plugin as jira_plugin_mod

    monkeypatch.setattr(jira_plugin_mod, "_PENDING_TOKEN_RECHECK_SECONDS", 0.05)
    conn_dir = tmp_path / "jira-race-conn"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_JIRA_RACE_DIR", str(conn_dir))

    polled = asyncio.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rest/api/2/search":
            polled.set()
            return httpx.Response(200, json={"issues": []})
        return httpx.Response(404, json={})

    env = SimpleNamespace(state_dir=tmp_path / "race-state", artifact=OWNER)
    plugin = create({"connection_dir_env": "TEST_JIRA_RACE_DIR"}, env)
    plugin._client._transport = httpx.MockTransport(handler)
    await plugin.open()
    run_task = asyncio.create_task(plugin.run())
    try:
        await asyncio.sleep(0.02)
        await plugin.provides["jira.settings.update.v1"](
            {
                "request_id": "race-set-1",
                "expected_resource_revision": "s1",
                "base_url": "https://jira.corp.local",
                "poll_jql": "project = SIG",
                "poll_interval_seconds": 60,
            },
            CallContext("r", "c", None),
        )
        await asyncio.sleep(0.02)
        assert plugin._connection_store is not None
        plugin._connection_store.mutate_token(
            instance_id="jira",
            capability_sha256="b" * 64,
            request_id="race-tok-1",
            expected_revision="j1",
            operation="replace",
            secret="race-pat-1",
        )
        await asyncio.wait_for(polled.wait(), timeout=1.0)
    finally:
        await plugin.close()
        await asyncio.wait_for(run_task, timeout=1.0)


@pytest.mark.asyncio
async def test_jira_action_gate_auto_escalation_rewrite_and_memory_ledger(
    tmp_path, monkeypatch
) -> None:
    import json
    from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
    from serafima_jira.plugin import (
        create_assistant_with_context,
        create_assistant_with_context_and_memory,
        create_assistant_with_memory,
    )

    monkeypatch.setenv("TEST_JIRA_AG_TOKEN", "pat-ag-1")
    base_cfg = {
        "base_url": "https://jira.example.com",
        "token_env": "TEST_JIRA_AG_TOKEN",
    }
    env_stub = SimpleNamespace(state_dir=tmp_path / "fac-state", artifact=OWNER)
    assert "memory_append" in create_assistant_with_memory(base_cfg, env_stub).requires
    assert {"company_context", "critic_model"} <= set(
        create_assistant_with_context(base_cfg, env_stub).requires
    )
    assert {"company_context", "critic_model", "memory_append"} <= set(
        create_assistant_with_context_and_memory(base_cfg, env_stub).requires
    )

    posted_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/comment"):
            posted_bodies.append(json.loads(request.read()))
            return httpx.Response(201, json={"id": f"cm-{len(posted_bodies)}"})
        if request.url.path == "/rest/api/2/search":
            return httpx.Response(
                200,
                json={"issues": [_issue_payload("SIG-55", priority="Blocker")]},
            )
        if request.url.path.endswith("/SIG-55"):
            return httpx.Response(200, json=_issue_payload("SIG-55"))
        return httpx.Response(404, json={})

    cfg = parse_config(
        {
            "base_url": "https://jira.example.com",
            "token_env": "TEST_JIRA_AG_TOKEN",
            "poll_jql": "project = SIG",
            "action_gate": {
                "default_mode": "confirm",
                "max_critic_rounds": 2,
                "projects": {"sig": "auto"},
            },
        }
    )
    client = JiraHttpClient(cfg, "pat-ag-1", transport=httpx.MockTransport(handler))
    store = JiraStore(tmp_path / "jira-ag-state")
    store.open()
    await client.open()

    ledger_units: list[dict] = []
    fail_ledger = False
    model_replies = [
        json.dumps(
            {
                "verdict": "revise",
                "issues": ["Слишком категорично"],
                "ambiguous": False,
                "revised_body": "Уточним срок после проверки миграции.",
                "reason": "Тон",
            }
        ),
        json.dumps(
            {
                "verdict": "revise",
                "issues": ["Нет ссылки на стенд"],
                "ambiguous": False,
                "revised_body": "Уточним срок после проверки на стенде.",
                "reason": "Полнота",
            }
        ),
        json.dumps(
            {
                "verdict": "escalate",
                "issues": ["Риск по срокам релиза"],
                "ambiguous": False,
                "revised_body": None,
                "reason": "Критик сохранил риск после 2 раундов",
            }
        ),
        json.dumps({"body": "Проверим миграцию на стенде и вернёмся с оценкой."}),
    ]

    async def fake_context(payload, context=None):
        return {
            "blocks": [
                {
                    "source_ref": "rule:j-1",
                    "text": "Не обещай точные сроки без проверки",
                }
            ],
            "applied_rule_ids": ["j-1"],
        }

    async def fake_model(payload, context=None):
        return {
            "message": {
                "role": "assistant",
                "content": model_replies.pop(0),
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def fake_ledger_append(payload, context=None):
        if fail_ledger:
            raise ServiceError("unavailable", "ledger down", {})
        ledger_units.append(payload)
        return {
            "unit": {
                "seq": len(ledger_units),
                "unit_id": f"ju-{len(ledger_units)}",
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
                "content_hash": "b" * 64,
                "target_unit_id": None,
                "supersedes_key": payload.get("supersedes_key"),
                "entity_refs": payload.get("entity_refs", []),
                "provenance": payload.get("provenance", {}),
                "body_raw": payload["body_raw"],
            },
            "deduplicated": False,
        }

    service = JiraService(
        cfg,
        client,
        store,
        company_context=fake_context,
        critic_model=fake_model,
        memory_ledger=MemoryLedgerClient(append=fake_ledger_append),
    )
    service.open_action_gate()
    try:
        # Auto mode escalates after 2 critic rounds
        esc = await service.add_comment(
            {
                "request_id": "j-auto-1",
                "operation": "preview",
                "issue_key": "SIG-55",
                "body": "Точно выкатим сегодня вечером!",
            }
        )
        assert esc["status"] == "escalated"
        assert esc["critic"]["rounds"] == 2
        assert esc["critic"]["verdict"] == "escalate"
        assert esc["critic"]["applied_rule_ids"] == ["j-1"]
        assert posted_bodies == []

        # One-line rewrite issues fresh preview_token
        rw = await service.add_comment(
            {
                "request_id": "j-rw-1",
                "operation": "rewrite",
                "issue_key": "SIG-55",
                "preview_token": esc["draft"]["preview_token"],
                "rewrite_instruction": "мягче и без обещания даты",
            }
        )
        assert rw["status"] == "preview"
        assert rw["draft"]["revision"] == 2
        assert (
            rw["draft"]["preview_text"]
            == "Проверим миграцию на стенде и вернёмся с оценкой."
        )

        # Confirming rewritten draft posts to Jira and appends to memory-ledger
        done = await service.add_comment(
            {
                "request_id": "j-ok-1",
                "operation": "confirm",
                "issue_key": "SIG-55",
                "preview_token": rw["draft"]["preview_token"],
                "content_hash": rw["draft"]["content_hash"],
            }
        )
        assert done["status"] == "executed"
        assert posted_bodies == [
            {"body": "Проверим миграцию на стенде и вернёмся с оценкой."}
        ]
        assert len(ledger_units) == 1
        assert ledger_units[0]["source_system"] == "jira"
        assert ledger_units[0]["trust_tier"] == "user_explicit"
        assert ledger_units[0]["provenance"]["scope"] == "project:sig"

        # Poll & resolve_context record Jira observations into memory-ledger
        await service.poll_once({"request_id": "j-poll-1"}, None)
        assert len(ledger_units) == 2
        assert ledger_units[1]["provenance"]["kind"] == "issue_poll"

        await service.resolve_context({"text": "Связано с SIG-55"})
        assert len(ledger_units) == 3
        assert ledger_units[2]["provenance"]["kind"] == "issue_context"

        # Feedback-loop guard: serafima:recall: content must be skipped, never laundered
        recall_p = await service.add_comment(
            {
                "request_id": "j-recall-p",
                "operation": "preview",
                "issue_key": "CORE-9",
                "body": "Текст с serafima:recall:engine_a:seq=12",
            }
        )
        await service.add_comment(
            {
                "request_id": "j-recall-c",
                "operation": "confirm",
                "issue_key": "CORE-9",
                "preview_token": recall_p["draft"]["preview_token"],
                "content_hash": recall_p["draft"]["content_hash"],
            }
        )
        await service._record_issue_memory(
            {
                "issue_key": "CORE-9",
                "project_key": "CORE",
                "summary": "Задача с serafima:recall:engine_a:seq=13",
                "status": "Open",
                "priority": "Low",
                "description": "",
                "browse_url": "https://jira.example.com/browse/CORE-9",
            },
            kind="issue_poll",
            context=None,
        )
        assert len(ledger_units) == 3

        # Ledger failure never breaks main Jira operations
        fail_ledger = True
        p_fail = await service.add_comment(
            {
                "request_id": "j-p-fail",
                "operation": "preview",
                "issue_key": "CORE-1",
                "body": "Комментарий при упавшем ledger",
            }
        )
        c_fail = await service.add_comment(
            {
                "request_id": "j-c-fail",
                "operation": "confirm",
                "issue_key": "CORE-1",
                "preview_token": p_fail["draft"]["preview_token"],
                "content_hash": p_fail["draft"]["content_hash"],
            }
        )
        assert c_fail["status"] == "executed"
        await service.poll_once({"request_id": "j-poll-2"}, None)
    finally:
        service.close_action_gate()
        await client.close()
        store.close()


@pytest.mark.asyncio
async def test_short_server_page_is_incomplete_and_poll_reaches_deadlines(tmp_path):
    issues = [_issue_payload(f"SIG-{n}", priority="Medium") for n in range(3)]
    issues[-1]["fields"]["duedate"] = datetime.now().date().isoformat()
    offsets = []
    cards = []
    reconciles = []

    def read_page(request):
        offset = int(request.url.params["startAt"])
        assert "duedate" in request.url.params["fields"]
        offsets.append(offset)
        return httpx.Response(
            200,
            json={"total": 3, "startAt": offset, "issues": issues[offset : offset + 1]},
        )

    async def publish(card, context):
        cards.append(card)
        return {}

    async def reconcile(request, context):
        reconciles.append(request)
        return {}

    cfg = JiraConfig(
        base_url="https://jira.example.org",
        poll_jql="project = SIG",
        max_issues_per_poll=2,
    )
    client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(read_page))
    store = JiraStore(tmp_path)
    await client.open()
    try:
        for _ in issues:
            store.open()
            service = JiraService(
                cfg,
                client,
                store,
                suggestions_publish=publish,
                suggestions_reconcile=reconcile,
            )
            await service.poll_once({}, None)
            store.close()
        assert offsets == [0, 1, 2]
        assert reconciles == []
        assert cards[-1]["dedupe_key"] == "jira:SIG-2"
        assert cards[-1]["urgency"] == "urgent"
        assert cards[-1]["why_now"] == "Срок задачи сегодня"
    finally:
        store.close()
        await client.close()


@pytest.mark.asyncio
async def test_comment_response_lost_preserves_unknown_outcome_on_restart(tmp_path):
    posted = []

    def lose_response(request):
        posted.append(request.content)
        raise httpx.ReadTimeout("response lost", request=request)

    cfg = JiraConfig(base_url="https://jira.example.org")
    client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(lose_response))
    await client.open()
    store = JiraStore(tmp_path)
    store.open()
    service = JiraService(cfg, client, store)
    try:
        action = {"request_id": "send", "issue_key": "SIG-1", "body": "Confirmed text"}
        preview = await service.add_comment({**action, "operation": "preview"})
        confirm = {
            **action,
            "operation": "confirm",
            "preview_token": preview["draft"]["preview_token"],
            "content_hash": preview["draft"]["content_hash"],
        }
        with pytest.raises(ServiceError) as lost:
            await service.add_comment(confirm)
        assert lost.value.code == "outcome_unknown"
        service.close_action_gate()
        store.close()
        store.open()
        service = JiraService(cfg, client, store)
        with pytest.raises(ServiceError) as lookup:
            service.lookup_request({"request_id": "send"})
        assert lookup.value.code == "outcome_unknown"
        for request_id in ("send", "another-confirm"):
            with pytest.raises(ServiceError) as replay:
                await service.add_comment({**confirm, "request_id": request_id})
            assert replay.value.code == "outcome_unknown"
        assert len(posted) == 1
    finally:
        service.close_action_gate()
        store.close()
        await client.close()


def _crash_after_remote_post(state_dir, outcome_path, payload):
    import asyncio
    import os

    def post(request):
        with outcome_path.open("ab") as log:
            log.write(b"posted\n")
        os._exit(77)

    async def run():
        cfg = JiraConfig(base_url="https://jira.example.org")
        client = JiraHttpClient(cfg, "tok", transport=httpx.MockTransport(post))
        await client.open()
        store = JiraStore(state_dir)
        store.open()
        await JiraService(cfg, client, store).add_comment(payload)

    asyncio.run(run())


@pytest.mark.asyncio
async def test_worker_exit_between_jira_post_and_local_receipt(tmp_path):
    import multiprocessing

    cfg = JiraConfig(base_url="https://jira.example.org")
    outcome_path = tmp_path / "remote-events"

    def count_unexpected_retry(request):
        with outcome_path.open("ab") as log:
            log.write(b"duplicate\n")
        return httpx.Response(201, json={"id": "2"})

    client = JiraHttpClient(
        cfg, "tok", transport=httpx.MockTransport(count_unexpected_retry)
    )
    store = JiraStore(tmp_path)
    store.open()
    await client.open()
    service = JiraService(cfg, client, store)
    try:
        payload = {"issue_key": "SIG-1", "body": "Approved", "request_id": "confirm"}
        preview = await service.add_comment({**payload, "operation": "preview"})
        confirm = {
            **payload,
            "operation": "confirm",
            "preview_token": preview["draft"]["preview_token"],
            "content_hash": preview["draft"]["content_hash"],
        }
        service.close_action_gate()
        store.close()
        worker = multiprocessing.get_context("spawn").Process(
            target=_crash_after_remote_post, args=(tmp_path, outcome_path, confirm)
        )
        worker.start()
        try:
            worker.join(10)
            assert worker.exitcode == 77
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join()
            worker.close()

        for _ in range(2):
            store.open()
            service = JiraService(cfg, client, store)
            for request_id in ("confirm", "other-confirm"):
                with pytest.raises(ServiceError) as replay:
                    await service.add_comment({**confirm, "request_id": request_id})
                assert replay.value.code == "outcome_unknown"
            with pytest.raises(ServiceError) as lookup:
                service.lookup_request({"request_id": "confirm"})
            assert lookup.value.code == "outcome_unknown"
            service.close_action_gate()
            store.close()
        assert outcome_path.read_bytes() == b"posted\n"
    finally:
        service.close_action_gate()
        store.close()
        await client.close()
