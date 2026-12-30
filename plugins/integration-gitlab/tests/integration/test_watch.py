"""Synthetic managed polling, exact pins and durable no-replay boundaries."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import replace as replace_config
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from serafima_plugin_api import CallContext, PackageIdentity, ServiceError

from serafima_gitlab import managed, watch_store
from serafima_gitlab.connection import ManagedConnectionStore
from serafima_gitlab.infrastructure.http import GitLabHttp
from serafima_gitlab.watch_contracts import canonical_sha256
from serafima_gitlab.watch_reader import FILTERS

from test_reader import GitLabFixture, ROOT, MR_ROUTE, HEAD, OTHER, summary
from test_watch_store import ACCOUNT, PIN, PROJECT, row

CTX = CallContext("watch-test", "owner-command", None)
URL = ROOT + "/team/repo/-/merge_requests/4"


class Fixture:
    def __init__(self):
        self.base = GitLabFixture()
        self.calls = []
        self.model_calls = []
        self.rows = [self.base.mr]
        self.user = 204
        self.list_headers = None
        self.fail_list = None
        self.hold_model = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def http(self, request):
        self.calls.append(request)
        path = request.url.raw_path.split(b"?", 1)[0].decode()
        if path == "/api/v4/user":
            return httpx.Response(
                200, json={"id": self.user, "username": "fixture-owner"}
            )
        if path == "/api/v4/projects/team%2Frepo":
            return httpx.Response(
                200,
                json={
                    "id": 17,
                    "path_with_namespace": "team/repo",
                    "web_url": ROOT + "/team/repo",
                },
            )
        if path == "/api/v4/projects/17/merge_requests":
            assert {k: request.url.params[k] for k in FILTERS} == FILTERS
            assert not {"reviewer_id", "assignee_id"} & set(request.url.params)
            if self.fail_list is not None:
                return httpx.Response(self.fail_list)
            return httpx.Response(
                200,
                json=self.rows,
                headers=self.list_headers
                or {
                    "X-Page": "1",
                    "X-Per-Page": "100",
                    "X-Total": str(len(self.rows)),
                    "X-Total-Pages": "1" if self.rows else "0",
                    "X-Next-Page": "",
                },
            )
        if path == "/api/v4/projects/23/repository/files/src%2Fnew.py/raw":
            assert request.url.params["ref"] == self.base.mr["sha"]
            return httpx.Response(200, content=self.base.new)
        if path.startswith(MR_ROUTE + "/versions/") and path.rsplit("/", 1)[1] == str(
            self.base.detail["id"]
        ):
            return httpx.Response(200, json=self.base.detail)
        return await self.base(
            httpx.Request(
                request.method,
                request.url,
                headers={"PRIVATE-TOKEN": "synthetic-reader-token"},
            )
        )

    async def model(self, alias, payload, context):
        self.model_calls.append(
            {"alias": alias, "payload": payload, "context": context}
        )
        if self.hold_model and alias == "analysis_model":
            self.entered.set()
            await self.release.wait()
        content = {"findings": []} if alias == "analysis_model" else {"decisions": []}
        return {
            "message": {
                "role": "assistant",
                "content": json.dumps(content),
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    def advance(self):
        self.base.mr["sha"] = OTHER
        self.base.mr["diff_refs"]["head_sha"] = OTHER
        self.base.versions = [summary(OTHER, 10)]
        self.base.detail = {**self.base.detail, **summary(OTHER, 10)}


@pytest_asyncio.fixture
async def opened(tmp_path, monkeypatch):
    fixture = Fixture()
    directory = tmp_path / "credentials"
    state = tmp_path / "plugin"
    monkeypatch.setenv("WATCH_TEST_CONNECTION", str(directory))
    monkeypatch.setattr(
        managed,
        "GitLabHttp",
        lambda config, *, token: GitLabHttp(
            config, token=token, transport=httpx.MockTransport(fixture.http)
        ),
    )

    def create():
        env = SimpleNamespace(
            state_dir=state,
            instance_id="gitlab",
            artifact=PackageIdentity(
                "serafima-integration-gitlab",
                "0.1.2",
                "serafima_gitlab",
                "editable",
                "a" * 64,
                None,
            ),
            call=fixture.model,
        )
        return managed.create_managed(
            {"connection_dir_env": "WATCH_TEST_CONNECTION"}, env
        )

    plugin = create()
    await plugin.open()
    store = ManagedConnectionStore(directory)
    try:
        yield plugin, store, fixture, create
    finally:
        fixture.release.set()
        await plugin.close()


def configure(url=URL, request_id="watch", revision="gw1"):
    return {
        "request_id": request_id,
        "expected_resource_revision": revision,
        "enabled": True,
        "url": url,
    }


def replace(store, token="synthetic-reader-token", url=ROOT):
    return store.replace(
        {
            "request_id": "credential-" + token,
            "expected_resource_revision": store.status()["resource_revision"],
            "base_url": url,
            "token": token,
        }
    )


async def setup(opened, url=URL):
    plugin, store, fixture, _ = opened
    replace(store)
    receipt = await plugin.watch_configure(configure(url), CTX)
    assert receipt["command_id"] == "watch_configure"
    assert receipt["result"]["project"]["project_id"] == 17
    await plugin._watcher.poll_once()
    return plugin, store, fixture


@pytest.mark.asyncio
async def test_default_disabled_has_no_http_or_model_and_no_credential_access(opened):
    plugin, _, fixture, _ = opened
    task = asyncio.create_task(plugin.run())
    await asyncio.sleep(0.01)
    await plugin.close()
    await task
    assert fixture.calls == fixture.model_calls == []
    assert not plugin._store._directory.exists()


@pytest.mark.asyncio
async def test_seed_report_is_pinned_once_and_exact_raw_owned_reference(opened):
    plugin, _, fixture = await setup(opened)
    assert await plugin._watcher.process_once()
    page = await plugin.inbox_read({"cursor": None, "limit": 20}, CTX)
    assert len(page["items"]) == 1
    item = page["items"][0]
    assert item["status"] == "reviewed"
    assert json.loads(item["revision_json"])["head_sha"] == HEAD
    assert len(fixture.model_calls) == 2 and all(
        c["context"] is None for c in fixture.model_calls
    )
    response = await plugin.inbox_report({"ref": item["report_ref"]}, CTX)
    assert response["ref"] == item["report_ref"]
    assert (
        hashlib.sha256(response["report_json"].encode()).hexdigest()
        == item["report_ref"]["report_sha256"]
    )
    assert (
        hashlib.sha256(response["revision_json"].encode()).hexdigest()
        == item["revision_sha256"]
    )
    assert json.loads(response["report_json"])["revision"] == json.loads(
        response["revision_json"]
    )
    fixture.base.mr["title"] = "Another author and CI status"
    fixture.base.mr["author"] = {"id": 999}
    fixture.base.mr["head_pipeline"]["status"] = "failed"
    await plugin._watcher.poll_once()
    assert not await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 2
    assert await plugin.inbox_report({"ref": item["report_ref"]}, CTX) == response
    for key, value in [
        ("provider_instance_id", "foreign"),
        ("project_id", 23),
        ("report_sha256", "f" * 64),
        ("revision_sha256", "e" * 64),
    ]:
        supplied = {**item["report_ref"], key: value}
        with pytest.raises(ServiceError):
            await plugin.inbox_report({"ref": supplied}, CTX)


@pytest.mark.asyncio
async def test_complete_project_baseline_does_not_review_backlog_then_new_revision_once(
    opened,
):
    plugin, _, fixture = await setup(opened, ROOT + "/team/repo")
    assert await plugin._watcher.process_once()
    assert fixture.model_calls == []
    assert not (await plugin.inbox_read({"cursor": None, "limit": 20}, CTX))["items"]
    fixture.advance()
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 2
    await plugin._watcher.poll_once()
    assert not await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 2


@pytest.mark.asyncio
async def test_seed_adopts_exact_current_manual_report_without_second_model_turn(
    opened,
):
    plugin, store, fixture, _ = opened
    replace(store)
    manual = await plugin.review({"url": URL}, CTX)
    assert len(fixture.model_calls) == 2
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert item["report_ref"]["report_id"] == manual["report_id"]
    assert len(fixture.model_calls) == 2


@pytest.mark.asyncio
async def test_interrupted_attempt_restart_is_unknown_without_model_replay(opened):
    plugin, _, fixture = await setup(opened)
    fixture.hold_model = True
    attempt = asyncio.create_task(plugin._watcher.process_once())
    await asyncio.wait_for(fixture.entered.wait(), 2)
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    await plugin.close()
    restarted = opened[3]()
    await restarted.open()
    try:
        await restarted._watcher.poll_once()
        assert not await restarted._watcher.process_once()
        item = (await restarted.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][
            0
        ]
        assert item["status"] == "unknown" and item["report_ref"] is None
        with pytest.raises(ServiceError) as unknown:
            await restarted.review({"url": URL}, CTX)
        assert unknown.value.code == "analysis_unknown"
        assert len(fixture.model_calls) == 1
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_inbox_cursor_preserves_order_across_cold_reopen(opened, monkeypatch):
    plugin, _, fixture, create = opened
    store = plugin._watcher.store
    timestamps = iter(f"2026-11-25T00:00:0{i}+00:00" for i in range(3))
    monkeypatch.setattr(watch_store, "now", lambda: next(timestamps))
    store.configure(configure(ROOT + "/team/repo"), ACCOUNT, PROJECT, None)
    store.scan([])
    iids = sorted(
        (4, 5, 6),
        key=lambda iid: store.subject_key(PROJECT, {**PIN, "mr_iid": iid}),
        reverse=True,
    )
    store.scan([row(iid) for iid in iids])
    for iid in iids:
        key, expected = store.discovery()
        assert expected["mr_iid"] == iid
        store.resolved(key, expected, {**PIN, "mr_iid": iid})
    first = await plugin.inbox_read({"cursor": None, "limit": 1}, CTX)
    assert first["items"][0]["mr_iid"] == iids[-1]
    path = store.root / "watch" / "ledger.json"
    ledger_before = path.read_bytes()

    await plugin.close()
    restarted = create()
    await restarted.open()
    try:
        rest = await restarted.inbox_read(
            {"cursor": first["next_cursor"], "limit": 2}, CTX
        )
        assert rest["resource_revision"] == first["resource_revision"]
        assert [item["mr_iid"] for item in rest["items"]] == iids[1::-1]
        assert rest["next_cursor"] is None
        assert await restarted.inbox_read({"cursor": None, "limit": 1}, CTX) == first
        old = json.dumps({"revision": first["resource_revision"], "after": 2})
        old_cursor = base64.urlsafe_b64encode(old.encode()).decode().rstrip("=")
        with pytest.raises(ServiceError) as stale:
            await restarted.inbox_read({"cursor": old_cursor, "limit": 2}, CTX)
        assert stale.value.code == "stale_page"
        assert path.read_bytes() == ledger_before
        assert fixture.calls == fixture.model_calls == []
    finally:
        await restarted.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("pin_changed", [True, False], ids=["stale", "current"])
async def test_full_inbox_drains_existing_claim_after_owner_check(opened, pin_changed):
    plugin, connection, fixture = await setup(opened)
    watcher = plugin._watcher
    store = watcher.store
    key, seed = store.discovery()
    store.resolved(key, seed, PIN)
    pending_id = store.subject_key(PROJECT, PIN)
    fixture.advance()
    await watcher.poll_once()
    key, candidate = store.discovery()
    assert candidate["head_sha"] == OTHER

    # Populate the otherwise valid sealed ledger in one write. The cold owner
    # loads every retained row through the normal decoder before any operation.
    value = store.policy()
    pending = value["items"][pending_id]
    for iid in range(5, watch_store.MAX_ITEMS + 4):
        pin = {**PIN, "mr_iid": iid}
        item_id = store.subject_key(PROJECT, pin)
        value["items"][item_id] = {
            **pending,
            "inbox_id": item_id,
            "mr_iid": iid,
            "mr_url": row(iid)["mr_url"],
            "revision": pin,
            "revision_sha256": canonical_sha256(pin),
            "status": "unknown" if iid == 5 else "stale",
            "reason_code": "interrupted" if iid == 5 else "watch_changed",
            "finished_at": pending["discovered_at"],
        }
        value["inbox_revision"] += 1
    assert len(value["items"]) == watch_store.MAX_ITEMS
    store._save(value)
    await plugin.close()

    if not pin_changed:
        fixture.base = GitLabFixture()
        fixture.base.detail["diffs"] = []
        fixture.rows = [fixture.base.mr]
    fixture.user = 205
    restarted = opened[3]()
    await restarted.open()
    try:
        watcher = restarted._watcher
        store = watcher.store
        calls_before = list(fixture.calls)
        assert not await watcher.process_once()
        assert fixture.calls == calls_before
        await watcher.poll_once()
        assert (await restarted.watch_status({}, CTX))["phase"] == "paused"
        assert not await watcher.process_once()
        assert store.observations()[pending_id] == pending

        fixture.user = ACCOUNT["user_id"]
        replace(connection, "synthetic-reconnected")
        calls_before = len(fixture.calls)
        await watcher.poll_once()
        authority_calls = fixture.calls[calls_before:]
        assert await watcher.process_once()
        assert [request.url.path for request in authority_calls] == ["/api/v4/user"]
        status = await restarted.watch_status({}, CTX)
        assert status["phase"] == "degraded"
        assert status["reason_code"] == "watch_item_capacity"
        assert status["unknown_count"] == status["pending_count"] == 1
        assert status["active_count"] == 0
        after = store.policy()
        assert after["requests"] == value["requests"]
        assert after["discoveries"] == {key: candidate}
        assert set(after["items"]) == set(value["items"])
        assert {k: v for k, v in after["items"].items() if k != pending_id} == {
            k: v for k, v in value["items"].items() if k != pending_id
        }
        finished = after["items"][pending_id]
        assert finished["revision"] == PIN
        if pin_changed:
            assert finished["status"] == "stale"
            assert finished["reason_code"] == "revision_changed"
            assert finished["report_ref"] is None
        else:
            assert finished["status"] == "partial"
            saved = await restarted.inbox_report({"ref": finished["report_ref"]}, CTX)
            assert json.loads(saved["report_json"])["revision"] == PIN
        assert fixture.model_calls == []

        with pytest.raises(ServiceError) as capacity:
            store.resolved(key, candidate, {**PIN, "version_id": 10, "head_sha": OTHER})
        assert capacity.value.code == "unavailable"
        assert store.policy() == after
        calls_before = list(fixture.calls)
        await watcher.poll_once()
        assert not await watcher.process_once()
        assert fixture.calls == calls_before
        assert store.policy() == after
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_analysis_deadline_is_terminal_unknown_without_model_replay(
    opened, monkeypatch
):
    plugin, _, fixture = await setup(opened)
    fixture.hold_model = True
    operation = plugin._operation

    @asynccontextmanager
    async def short_operation(selected=None):
        async with operation(selected) as (config, reader):
            yield replace_config(config, review_deadline_seconds=0.02), reader

    monkeypatch.setattr(plugin, "_operation", short_operation)
    assert await plugin._watcher.process_once()
    assert fixture.entered.is_set()
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert item["status"] == "unknown"
    assert item["reason_code"] == "gitlab_timeout" and item["report_ref"] is None
    assert (await plugin.watch_status({}, CTX))["active_count"] == 0
    assert not await plugin._watcher.process_once()
    with pytest.raises(ServiceError) as unknown:
        await plugin.review({"url": URL}, CTX)
    assert unknown.value.code == "analysis_unknown"
    assert len(fixture.model_calls) == 1


@pytest.mark.asyncio
async def test_origin_and_account_change_pause_without_project_or_model_effects(opened):
    plugin, store, fixture = await setup(opened)
    fixture.user = 999
    replace(store, "rotated-reader-token")
    await plugin._watcher.poll_once()
    assert (await plugin.watch_status({}, CTX))["reason_code"] == "account_changed"
    assert not await plugin._watcher.process_once()
    before = len(fixture.calls)
    await plugin._watcher.poll_once()
    assert len(fixture.calls) == before
    replace(store, "other-origin-token", "https://other.invalid")
    await plugin._watcher.poll_once()
    assert (await plugin.watch_status({}, CTX))["reason_code"] == "origin_changed"
    assert len(fixture.calls) == before and fixture.model_calls == []


@pytest.mark.asyncio
async def test_partial_or_changed_listing_never_commits_first_baseline(opened):
    plugin, store, fixture, _ = opened
    replace(store)
    await plugin.watch_configure(configure(), CTX)
    fixture.list_headers = {"X-Total": "2", "X-Total-Pages": "1", "X-Next-Page": ""}
    from serafima_gitlab.domain.ports import SnapshotError

    with pytest.raises(SnapshotError):
        await plugin._watcher.poll_once()
    assert not (await plugin.watch_status({}, CTX))["baseline_complete"]
    assert fixture.model_calls == []
    assert (await plugin.inbox_read({"cursor": None, "limit": 20}, CTX))["items"] == []


@pytest.mark.asyncio
async def test_unexpected_poll_bug_is_not_converted_to_retry(opened, monkeypatch):
    plugin = opened[0]

    async def broken():
        raise RuntimeError("unexpected fixture bug")

    monkeypatch.setattr(plugin._watcher, "poll_once", broken)
    with pytest.raises(RuntimeError, match="unexpected fixture bug"):
        await plugin._watcher._poll_loop()


@pytest.mark.asyncio
async def test_manual_and_background_share_one_analysis_and_adopt_after_overlap(opened):
    plugin, store, fixture, _ = opened
    replace(store)
    fixture.hold_model = True
    manual = asyncio.create_task(plugin.review({"url": URL}, CTX))
    await asyncio.wait_for(fixture.entered.wait(), 2)
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    background = asyncio.create_task(plugin._watcher.process_once())
    await asyncio.sleep(0.01)
    assert not background.done() and len(fixture.model_calls) == 1
    fixture.release.set()
    report = await manual
    assert await background
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert item["report_ref"]["report_id"] == report["report_id"]
    assert len(fixture.model_calls) == 2


@pytest.mark.asyncio
async def test_revision_changes_after_discovery_never_silently_analyze_new_pin(
    opened, monkeypatch
):
    from serafima_gitlab.watch_reader import WatchReader

    plugin, _, fixture = await setup(opened)
    original = WatchReader.resolve
    changed = False

    async def resolve(reader, project, expected):
        nonlocal changed
        result = await original(reader, project, expected)
        if not changed:
            fixture.advance()
            changed = True
        return result

    monkeypatch.setattr(WatchReader, "resolve", resolve)
    assert await plugin._watcher.process_once()
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert item["status"] == "stale" and item["reason_code"] == "revision_changed"
    assert fixture.model_calls == []
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 2
    newest = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert json.loads(newest["revision_json"])["head_sha"] == OTHER
    assert newest["status"] == "reviewed"


@pytest.mark.asyncio
async def test_connection_generation_fences_inflight_model_and_same_account_watch_resumes(
    opened,
):
    plugin, store, fixture = await setup(opened)
    fixture.hold_model = True
    attempt = asyncio.create_task(plugin._watcher.process_once())
    await asyncio.wait_for(fixture.entered.wait(), 2)
    replace(store, "rotated-reader-token")
    fixture.release.set()
    assert await attempt
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert item["status"] == "unknown" and item["reason_code"] == "connection_changed"
    assert len(fixture.model_calls) == 1
    await plugin._watcher.poll_once()
    assert (await plugin.watch_status({}, CTX))["phase"] == "watching"
    assert not await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 1


@pytest.mark.asyncio
async def test_configure_receipt_dedup_conflict_and_stale_revision_need_no_extra_http(
    opened,
):
    plugin, store, fixture, _ = opened
    replace(store)
    body = configure()
    receipt = await plugin.watch_configure(body, CTX)
    calls = len(fixture.calls)
    assert await plugin.watch_configure(body, CTX) == receipt
    assert await plugin.watch_request({"request_id": body["request_id"]}, CTX) == {
        "status": "done",
        "receipt": receipt,
    }
    for change, code in [
        ({"url": ROOT + "/team/repo"}, "request_id_conflict"),
        ({"request_id": "second"}, "stale_revision"),
    ]:
        with pytest.raises(ServiceError) as rejected:
            await plugin.watch_configure({**body, **change}, CTX)
        assert rejected.value.code == code
    assert len(fixture.calls) == calls and fixture.model_calls == []
    disabled = {
        "enabled": False,
        "url": None,
        "request_id": "off",
        "expected_resource_revision": receipt["resource_revision"],
    }
    await plugin.watch_configure(disabled, CTX)
    assert len(fixture.calls) == calls
    assert (await plugin.watch_status({}, CTX))["phase"] == "disabled"


@pytest.mark.asyncio
async def test_foreign_configure_url_never_contacts_foreign_or_current_gitlab(opened):
    plugin, store, fixture, _ = opened
    replace(store)
    with pytest.raises(ServiceError) as rejected:
        await plugin.watch_configure(
            configure("https://foreign.invalid/team/repo/-/merge_requests/4"), CTX
        )
    assert rejected.value.code == "bad_request"
    assert fixture.calls == fixture.model_calls == []
    assert not (await plugin.watch_status({}, CTX))["enabled"]


@pytest.mark.asyncio
async def test_rate_limit_backoff_is_bounded_and_visible(opened, monkeypatch):
    from serafima_gitlab.domain.ports import SnapshotError

    plugin, _, _ = await setup(opened)
    delays = []

    async def limited():
        raise SnapshotError("rate_limited")

    async def wait(delay):
        delays.append(delay)
        if len(delays) == 4:
            plugin._watcher.stop.set()

    monkeypatch.setattr(plugin._watcher, "poll_once", limited)
    monkeypatch.setattr(plugin._watcher, "_wait", wait)
    await plugin._watcher._poll_loop()
    assert delays == [15, 30, 60, 120]
    status = await plugin.watch_status({}, CTX)
    assert status["phase"] == "degraded" and status["reason_code"] == "rate_limited"


@pytest.mark.asyncio
async def test_optional_list_sha_and_diff_refs_seed_baseline_then_verify_changes_without_backlog(
    opened,
):
    plugin, store, fixture, _ = opened
    fixture.rows = [
        {k: v for k, v in fixture.base.mr.items() if k not in {"sha", "diff_refs"}}
    ]
    replace(store)
    await plugin.watch_configure(configure(ROOT + "/team/repo"), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    assert fixture.model_calls == []
    assert (await plugin.inbox_read({"cursor": None, "limit": 20}, CTX))["items"] == []
    fixture.rows[0]["title"] = "CI and title alone"
    fixture.rows[0]["updated_at"] = "2026-11-15T01:00:00Z"
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    assert fixture.model_calls == []
    fixture.advance()
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    item = (await plugin.inbox_read({"cursor": None, "limit": 20}, CTX))["items"][0]
    assert json.loads(item["revision_json"])["head_sha"] == OTHER
    assert len(fixture.model_calls) == 2


@pytest.mark.asyncio
async def test_semantic_failure_is_unknown_with_exact_report_not_fake_reviewed(opened):
    plugin, _, fixture = await setup(opened)

    async def invalid(alias, payload, context):
        fixture.model_calls.append({"alias": alias})
        return {
            "message": {"role": "assistant", "content": "not-json", "tool_calls": []},
            "finish_reason": "stop",
        }

    plugin._env.call = invalid
    assert await plugin._watcher.process_once()
    item = (await plugin.inbox_read({"cursor": None, "limit": 1}, CTX))["items"][0]
    assert (
        item["status"] == "unknown" and item["reason_code"] == "analysis_invalid_json"
    )
    raw = await plugin.inbox_report({"ref": item["report_ref"]}, CTX)
    assert json.loads(raw["report_json"])["status"] == "verification_unknown"
    assert len(fixture.model_calls) == 1
    await plugin._watcher.poll_once()
    assert not await plugin._watcher.process_once()
    assert len(fixture.model_calls) == 1


@pytest.mark.asyncio
async def test_unexpected_run_failure_is_rethrown_after_store_lock_is_released(
    opened, monkeypatch
):
    plugin = opened[0]

    async def broken():
        raise RuntimeError("unexpected fixture failure")

    monkeypatch.setattr(plugin._watcher, "poll_once", broken)
    running = asyncio.create_task(plugin.run())
    try:
        with pytest.raises(ExceptionGroup, match="unhandled errors"):
            await running
        with pytest.raises(RuntimeError, match="unexpected fixture failure"):
            await plugin.close()
        assert plugin._watcher.store._state is None
        assert plugin._watcher.store._lock is None
    finally:
        plugin._watcher.tasks = []
        plugin._watcher.store.close()


@pytest.mark.asyncio
async def test_normal_poll_uses_start_to_start_fifteen_second_cadence(
    opened, monkeypatch
):
    plugin = opened[0]
    delays = []

    async def slow_read():
        await asyncio.sleep(0.02)

    async def wait(delay):
        delays.append(delay)
        plugin._watcher.stop.set()

    monkeypatch.setattr(plugin._watcher, "poll_once", slow_read)
    monkeypatch.setattr(plugin._watcher, "_wait", wait)
    await plugin._watcher._poll_loop()
    assert len(delays) == 1 and 14.0 < delays[0] < 14.995


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "change"),
    [
        ("author", None),
        ("reviewer", None),
        ("assignee", None),
        ("project", None),
        ("reviewer", "revoke_assignment"),
        ("project", "new_revision"),
        ("author", "disable_publication"),
        ("reviewer", "change_account"),
        ("project", "lost_post_response"),
        ("project", "cached"),
    ],
)
async def test_watch_scope_confirmation_and_revision_bound_publication(
    opened, role, change
):
    plugin, store, fixture, _ = opened
    replace(store)
    original = fixture.http
    notes = []
    filters = []
    enabled = False
    user = {"id": fixture.user}
    fixture.base.mr.update(
        author=user if role == "author" else {"id": 999},
        reviewers=[user] if role == "reviewer" else [],
        assignees=[user] if role == "assignee" else [],
    )

    async def scoped(request):
        path = request.url.path
        if path == "/api/v4/merge_requests":
            field = next(
                k
                for k in ("assignee_id", "reviewer_id", "author_id")
                if k in request.url.params
            )
            assert request.url.params[field] == str(fixture.user)
            filters.append(field)
            rows = [fixture.base.mr] if enabled and field == role + "_id" else []
            return httpx.Response(200, json=rows, headers={"X-Next-Page": ""})
        if path.endswith("/notes") and request.method == "POST":
            assert path == MR_ROUTE + "/notes"
            notes.append(json.loads(request.content))
            if change == "lost_post_response":
                raise httpx.ReadError("connection lost after sending")
            return httpx.Response(201, json={"id": 123})
        return await original(request)

    fixture.http = scoped
    fixture.rows = []
    scope = {
        "enabled": True,
        "urls": [ROOT + "/team/repo"] if role == "project" else [],
        "discover_account": True,
        "auto_publish": change != "disable_publication",
        "request_id": "scope",
        "expected_resource_revision": "gw1",
    }
    if change == "cached":
        await plugin.review({"url": URL}, CTX)
        assert len(fixture.model_calls) == 2
    await plugin.watch_configure(scope, CTX)
    await plugin._watcher.poll_once()
    enabled = True
    fixture.rows = [fixture.base.mr]
    await plugin._watcher.poll_once()
    # Discovery must survive another poll before the serial analysis worker catches up.
    await plugin._watcher.poll_once()
    if change == "new_revision":
        original_analyze = plugin._watcher._analyze_item

        async def advance_after_report(*args):
            report = await original_analyze(*args)
            fixture.advance()
            return report

        plugin._watcher._analyze_item = advance_after_report
    assert set(filters) == {"assignee_id", "reviewer_id", "author_id"}
    assert await plugin._watcher.process_once()
    if role in ("reviewer", "assignee"):
        assert not fixture.model_calls and not notes
        status = await plugin.watch_status({}, CTX)
        (assignment,) = status["awaiting_confirmation"]
        approval = {
            "inbox_id": assignment["inbox_id"],
            "expected_resource_revision": status["resource_revision"],
            "request_id": "approve",
        }
        if change == "change_account":
            replace(store, "new-synthetic-reader")
            assert not (await plugin.watch_status({}, CTX))["awaiting_confirmation"]
            with pytest.raises(ServiceError):
                await plugin.watch_confirm(approval, CTX)
            assert not fixture.model_calls and not notes
            return
        receipt = await plugin.watch_confirm(approval, CTX)
        if change == "revoke_assignment":
            fixture.base.mr["reviewers"] = []
        assert await plugin.watch_confirm(approval, CTX) == receipt
        assert await plugin._watcher.process_once()
    if change == "lost_post_response":
        (item,) = (await plugin.inbox_read({"cursor": None, "limit": 10}, CTX))["items"]
        assert item["publication"] == "unknown" and item["report_ref"]
        await plugin.close()
        restarted = opened[3]()
        await restarted.open()
        try:
            await restarted._watcher.poll_once()
            assert not await restarted._watcher.process_once()
            assert len(notes) == 1 and len(fixture.model_calls) == 2
        finally:
            await restarted.close()
        return
    if change not in (None, "cached"):
        assert not notes
        assert len(fixture.model_calls) == (0 if change == "revoke_assignment" else 2)
        return
    assert len(fixture.model_calls) == 2 and len(notes) == 1
    assert notes[0]["body"].startswith("### Автоматическое ревью Серафимы")
    assert (
        HEAD[:12] in notes[0]["body"] and URL + "/diffs?diff_id=9" in notes[0]["body"]
    )
    await plugin._watcher.poll_once()
    assert not await plugin._watcher.process_once()
    assert len(notes) == 1
