from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from serafima_plugin_api import CallContext, ConfigError, PackageIdentity, ServiceError
from serafima_plugin_sdk import PluginHarness, assert_result, compile_ui_catalog

from serafima_gitlab import managed
from serafima_gitlab.connection import ManagedConnectionStore
from serafima_gitlab.infrastructure.http import GitLabHttp
from serafima_gitlab.plugin import create_managed

from test_reader import GitLabFixture, ROOT

CONTEXT = CallContext("managed-run", "managed-call", None)
CANARY = "CAB-PLUGIN-SYNTHETIC-SECRET-829"


def replacement(request_id="r1", revision="g1", token=CANARY, base_url=ROOT):
    return {
        "request_id": request_id,
        "expected_resource_revision": revision,
        "base_url": base_url,
        "token": token,
    }


def plugin(tmp_path, monkeypatch):
    directory = tmp_path / "connection"
    state = tmp_path / "gitlab"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("SYNTHETIC_CONNECTION_DIR", str(directory))
    calls = []

    async def model(alias, payload, context):
        calls.append({"alias": alias, "payload": payload})
        content = {"findings": []} if alias == "analysis_model" else {"decisions": []}
        return {
            "message": {
                "role": "assistant",
                "content": json.dumps(content),
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    env = SimpleNamespace(
        state_dir=state,
        instance_id="gitlab",
        call=model,
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.1",
            "serafima_gitlab",
            "editable",
            "a" * 64,
            None,
        ),
    )
    return (
        create_managed({"connection_dir_env": "SYNTHETIC_CONNECTION_DIR"}, env),
        ManagedConnectionStore(directory),
        calls,
        state,
    )


@pytest.mark.asyncio
async def test_missing_managed_connection_keeps_plugin_open_and_tools_available(
    tmp_path, monkeypatch
):
    instance, store, calls, _ = plugin(tmp_path, monkeypatch)
    await instance.open()
    try:
        assert not (tmp_path / "connection").exists()
        listed = await instance.list({"invocation_context": None}, CONTEXT)
        assert listed["tools"][0]["name"] == "gitlab_mr_analyze"
        assert await instance.connection_status({}, CONTEXT) == {
            "configured": False,
            "instance_url": None,
            "resource_revision": "g1",
        }
        with pytest.raises(ServiceError) as missing:
            await instance.check_connection({}, CONTEXT)
        assert missing.value.code == "not_configured"
        assert calls == []
        assert store.settings()["review_deadline_seconds"] == "300"
    finally:
        await instance.close()


@pytest.mark.asyncio
async def test_inflight_connection_and_deadline_frozen_next_call_uses_replacement(
    tmp_path, monkeypatch
):
    instance, store, _, _ = plugin(tmp_path, monkeypatch)
    store.replace(replacement())
    started, release = asyncio.Event(), asyncio.Event()
    clients, observed = [], []

    async def handler(request):
        token = request.headers["PRIVATE-TOKEN"]
        if token == CANARY:
            started.set()
            await release.wait()
        return httpx.Response(
            200, json={"id": 1, "username": "first" if token == CANARY else "second"}
        )

    def http(config, *, token):
        observed.append((config.review_deadline_seconds, token))
        client = GitLabHttp(config, transport=httpx.MockTransport(handler), token=token)
        clients.append(client)
        return client

    monkeypatch.setattr(managed, "GitLabHttp", http)
    task = asyncio.create_task(instance.check_connection({}, CONTEXT))
    try:
        await asyncio.wait_for(started.wait(), 3)
        store.replace(replacement("r2", "g2", "ReplacementSyntheticSecret"))
        store.set_review_deadline(
            {
                "request_id": "setting",
                "expected_resource_revision": "s1",
                "review_deadline_seconds": "60",
            }
        )
        release.set()
        assert (await asyncio.wait_for(task, 3))["username"] == "first"
        assert (await instance.check_connection({}, CONTEXT))["username"] == "second"
        assert observed == [(300.0, CANARY), (60.0, "ReplacementSyntheticSecret")]
        assert all(client._client is None for client in clients)
        store.remove({"request_id": "remove", "expected_resource_revision": "g3"})
        with pytest.raises(ServiceError) as missing:
            await instance.check_connection({}, CONTEXT)
        assert missing.value.code == "not_configured"
        assert len(observed) == 2
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await instance.close()


@pytest.mark.asyncio
async def test_managed_review_never_sends_credential_to_model_or_reports(
    tmp_path, monkeypatch
):
    instance, store, calls, state = plugin(tmp_path, monkeypatch)
    store.replace(replacement())
    fixture = GitLabFixture()
    seen = []

    async def handler(request):
        seen.append(request.headers["PRIVATE-TOKEN"])
        assert request.headers["PRIVATE-TOKEN"] == CANARY
        if request.url.path == "/api/v4/user":
            return httpx.Response(200, json={"id": 204, "username": "fixture-owner"})
        forwarded = httpx.Request(
            request.method,
            request.url,
            headers={"PRIVATE-TOKEN": "synthetic-reader-token"},
        )
        return await fixture(forwarded)

    monkeypatch.setattr(
        managed,
        "GitLabHttp",
        lambda config, *, token: GitLabHttp(
            config, transport=httpx.MockTransport(handler), token=token
        ),
    )
    await instance.open()
    try:
        report = await instance.review(
            {"url": ROOT + "/team/repo/-/merge_requests/4"}, CONTEXT
        )
    finally:
        await instance.close()
    assert report["status"] == "reviewed"
    assert [item["alias"] for item in calls] == ["analysis_model", "review_model"]
    assert CANARY not in json.dumps(calls) and CANARY not in json.dumps(report)
    assert seen and set(seen) == {CANARY}
    assert all(
        CANARY.encode() not in path.read_bytes()
        for path in state.rglob("*")
        if path.is_file()
    )


@pytest.mark.asyncio
async def test_check_failure_sanitizes_remote_body_and_leaves_saved_connection(
    tmp_path, monkeypatch
):
    instance, store, calls, _ = plugin(tmp_path, monkeypatch)
    store.replace(replacement())
    monkeypatch.setattr(
        managed,
        "GitLabHttp",
        lambda config, *, token: GitLabHttp(
            config,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(401, text=CANARY)
            ),
            token=token,
        ),
    )
    with pytest.raises(ServiceError) as rejected:
        await instance.check_connection({}, CONTEXT)
    assert rejected.value.code == "unauthorized"
    assert CANARY not in str(rejected.value) and CANARY not in json.dumps(
        rejected.value.details
    )
    assert (await instance.connection_status({}, CONTEXT))["configured"] is True
    assert calls == []


@pytest.mark.asyncio
async def test_settings_restart_and_public_operation_receipt(tmp_path, monkeypatch):
    instance, store, _, _ = plugin(tmp_path, monkeypatch)
    secret_receipt = store.replace(replacement())
    setting = {
        "request_id": "s1",
        "expected_resource_revision": "s1",
        "review_deadline_seconds": "600",
    }
    await instance.settings_set(setting, CONTEXT)
    await instance.close()
    restarted, _, _, _ = plugin(tmp_path, monkeypatch)
    assert await restarted.settings_read({}, CONTEXT) == {
        "review_deadline_seconds": "600",
        "resource_revision": "s2",
    }
    assert await restarted.connection_request({"request_id": "r1"}, CONTEXT) == {
        "status": "done",
        "receipt": secret_receipt,
    }
    assert CANARY not in json.dumps(
        await restarted.connection_request({"request_id": "r1"}, CONTEXT)
    )
    assert (await restarted.settings_history({"limit": 1}, CONTEXT))["changes"][0][
        "review_deadline_seconds"
    ] == "600"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,payload",
    [
        ("connection_status", {"token": CANARY}),
        ("settings_read", {"extra": CANARY}),
        ("connection_request", {}),
        ("settings_request", {"request_id": CANARY, "token": CANARY}),
        ("settings_history", {"limit": True}),
    ],
)
async def test_public_queries_reject_malformed_input_without_echo(
    tmp_path, monkeypatch, method, payload
):
    instance, _, _, _ = plugin(tmp_path, monkeypatch)
    with pytest.raises(ServiceError) as rejected:
        await getattr(instance, method)(payload, CONTEXT)
    assert rejected.value.code == "bad_request"
    assert CANARY not in str(rejected.value)


@pytest.mark.asyncio
async def test_managed_catalog_exposes_only_nonsecret_writer_and_real_docs(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SYNTHETIC_CONNECTION_DIR", str(tmp_path / "connection"))
    artifact = PackageIdentity(
        "serafima-integration-gitlab",
        "0.1.1",
        "serafima_gitlab",
        "editable",
        "a" * 64,
        None,
    )

    async def unexpected(*args):
        raise AssertionError("Settings must not invoke a model")

    def catalog_only(config, env):
        instance = create_managed(config, env)
        return SimpleNamespace(
            api_version=instance.api_version,
            plugin_id=instance.plugin_id,
            requires=instance.requires,
            contributions=instance.contributions,
            provides=instance.provides,
            open=instance.open,
            close=instance.close,
        )

    async with PluginHarness(
        catalog_only,
        {"connection_dir_env": "SYNTHETIC_CONNECTION_DIR"},
        "gitlab",
        tmp_path / "gitlab",
        artifact,
        {"analysis_model": unexpected, "review_model": unexpected},
    ) as harness:
        snapshot = harness.snapshot()
        core = compile_ui_catalog(snapshot, ["gitlab"])
        assert [row["command_id"] for row in core.command_definitions] == [
            "recheck_unknown",
            "set_review_deadline",
            "watch_configure",
            "watch_configure_scope",
            "watch_confirm",
        ]
        assert {row["local_id"] for row in core.ui_queries} == {
            "connection",
            "connection_check",
            "connection_request",
            "watch_status",
            "inbox",
            "inbox_report",
            "manual_reviews",
            "recheck_status",
            "review_report",
        }
        common = {
            "request_id": "query-1",
            "host_epoch": snapshot.host_epoch,
            "catalog_revision": snapshot.revision,
            "instance_id": "gitlab",
        }
        initial = assert_result(
            await harness.query({**common, "query_id": "settings", "input": {}}),
            "query-1",
        )
        assert initial == {"review_deadline_seconds": "300", "resource_revision": "s1"}
        receipt = assert_result(
            await harness.command(
                {
                    **common,
                    "request_id": "set-1",
                    "command_id": "set_review_deadline",
                    "input": {"review_deadline_seconds": "600"},
                    "expected_resource_revision": "s1",
                }
            ),
            "set-1",
        )
        assert receipt["result"] == {"review_deadline_seconds": "600"}
        document = await harness.docs_read("usage", "connection")
        assert "защищённым каналом" in json.dumps(document, ensure_ascii=False)
        assert CANARY not in json.dumps(core.body())


@pytest.mark.parametrize(
    "change",
    [
        {"token": CANARY},
        {"credential_file": "/unused"},
        {"base_url": ROOT},
        {"connection_dir_env": "invalid name"},
    ],
)
def test_managed_factory_rejects_ordinary_secret_configuration(
    tmp_path, monkeypatch, change
):
    instance, _, _, _ = plugin(tmp_path, monkeypatch)
    with pytest.raises(ConfigError) as rejected:
        create_managed(
            {"connection_dir_env": "SYNTHETIC_CONNECTION_DIR", **change}, instance._env
        )
    assert CANARY not in str(rejected.value)


@pytest.mark.asyncio
async def test_corrupt_store_does_not_fail_plugin_start_or_tools(tmp_path, monkeypatch):
    instance, _, calls, _ = plugin(tmp_path, monkeypatch)
    directory = tmp_path / "connection"
    directory.mkdir(mode=0o700)
    database = directory / "connection.sqlite3"
    database.write_bytes(b"Synthetic corrupted connection store")
    database.chmod(0o600)
    await instance.open()
    try:
        assert (await instance.list({"invocation_context": None}, CONTEXT))["tools"][0][
            "name"
        ] == "gitlab_mr_analyze"
        with pytest.raises(ServiceError) as rejected:
            await instance.check_connection({}, CONTEXT)
        assert rejected.value.code == "unavailable" and calls == []
    finally:
        await instance.close()
