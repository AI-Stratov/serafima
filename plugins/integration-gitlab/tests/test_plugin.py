from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace

import httpx
import pytest
from serafima_plugin_api import CallContext, ConfigError, PackageIdentity, ServiceError
from serafima_plugin_api.context import canonical_json

from serafima_gitlab.application.snapshot import metadata_sha256, snapshot_record
from serafima_gitlab.config import GitLabConfig, parse_config
from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.http import GitLabHttp, ReadBudget
from serafima_gitlab.infrastructure.reader import GitLabSnapshotReader
from serafima_gitlab.infrastructure.state_files import state_directory
from serafima_gitlab.plugin import create

from test_reader import GitLabFixture, ROOT, collect

CONTEXT = CallContext("run-1", "call-1", None)


def plugin(tmp_path, **config):
    async def unexpected(*args):
        raise AssertionError("Unrequested model call")

    env = SimpleNamespace(
        state_dir=tmp_path,
        instance_id="gitlab",
        call=unexpected,
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            "0.1.0",
            "serafima_gitlab",
            "editable",
            "a" * 64,
            None,
        ),
    )
    return create(
        {"base_url": ROOT, "credential_env": "SYNTHETIC_GITLAB_TOKEN", **config}, env
    )


@pytest.mark.parametrize(
    "config",
    [
        {"base_url": ROOT},
        {
            "base_url": ROOT,
            "credential_env": "TOKEN",
            "credential_file": "/tmp/synthetic-token",
        },
        {"base_url": ROOT, "credential_file": "relative-token"},
        {"base_url": ROOT, "credential_file": True},
    ],
)
def test_single_credential_source_is_required(config):
    with pytest.raises(ConfigError):
        parse_config(config)


@pytest.mark.asyncio
async def test_open_and_tools_are_available_without_reading_credential(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("SYNTHETIC_GITLAB_TOKEN", raising=False)
    instance = plugin(tmp_path)
    await instance.open()
    listed = await instance.provides["tools.list.v1"](
        {"invocation_context": None}, CONTEXT
    )
    assert listed["tools"][0]["name"] == "gitlab_mr_analyze"
    assert len(instance.contributions) == 1
    with pytest.raises(ServiceError, match="GitLab пока не подключён") as error:
        await instance.provides["gitlab.connection.check.v0"]({}, CONTEXT)
    assert error.value.code == "not_configured" and error.value.details == {}
    await instance.close()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_file_credential_check_reads_only_current_user(tmp_path, monkeypatch):
    token_path = tmp_path / "token"
    token_path.write_text("synthetic-file-token\n")
    monkeypatch.setenv("SYNTHETIC_GITLAB_TOKEN", "must-not-fallback")
    config = parse_config({"base_url": ROOT, "credential_file": str(token_path)})
    calls = []

    async def current_user(request):
        calls.append(request)
        assert request.method == "GET" and request.url.path == "/api/v4/user"
        assert request.headers["PRIVATE-TOKEN"] == "synthetic-file-token"
        return httpx.Response(
            200, json={"id": 29, "username": "reader", "private_token": "never-export"}
        )

    reader = GitLabSnapshotReader(
        config,
        tmp_path,
        http=GitLabHttp(config, transport=httpx.MockTransport(current_user)),
    )
    try:
        assert await reader.check_connection() == {
            "status": "connected",
            "instance_url": ROOT,
            "user_id": 29,
            "username": "reader",
        }
        assert len(calls) == 1
    finally:
        await reader.close()


@pytest.mark.parametrize(
    "content,code",
    [
        (b"", "not_configured"),
        (b"first\nsecond", "invalid_credential"),
        (b" leading", "invalid_credential"),
        (b"x" * 16385, "invalid_credential"),
        (b"\xff", "invalid_credential"),
    ],
)
@pytest.mark.asyncio
async def test_bad_file_token_is_sanitized_and_never_falls_back(
    tmp_path, monkeypatch, content, code
):
    path = tmp_path / "token"
    path.write_bytes(content)
    monkeypatch.setenv("FALLBACK_MUST_NOT_BE_USED", "valid-synthetic-token")
    config = GitLabConfig(ROOT, credential_file=str(path))
    calls = []

    async def unexpected(request):
        calls.append(request)
        return httpx.Response(200, json={})

    http = GitLabHttp(config, transport=httpx.MockTransport(unexpected))
    try:
        with pytest.raises(SnapshotError) as error:
            await http.json("/user", ReadBudget(10000))
        assert error.value.code == code and str(error.value) == code
        assert calls == []
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_missing_file_is_lazy_and_auth_failure_does_not_fallback(
    tmp_path, monkeypatch
):
    path = tmp_path / "token"
    config = GitLabConfig(ROOT, credential_file=str(path))
    calls = []

    async def unauthorized(request):
        calls.append(request)
        return httpx.Response(401, text="sensitive-body")

    http = GitLabHttp(config, transport=httpx.MockTransport(unauthorized))
    try:
        with pytest.raises(SnapshotError, match="not_configured"):
            await http.json("/user", ReadBudget(1000))
        path.write_text("one-synthetic-token")
        monkeypatch.setenv("FALLBACK_MUST_NOT_BE_USED", "other-token")
        with pytest.raises(SnapshotError) as failure:
            await http.json("/user", ReadBudget(1000))
        assert failure.value.code == "unauthorized" and len(calls) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("payload", [{}, {"url": ROOT, "typo": True}, {"url": 1}])
@pytest.mark.asyncio
async def test_review_rejects_malformed_public_arguments(tmp_path, payload):
    instance = plugin(tmp_path)
    with pytest.raises(ServiceError) as error:
        await instance.review(payload, CONTEXT)
    assert error.value.code == "bad_request"
    await instance.close()


@pytest.mark.asyncio
async def test_snapshot_public_projection_and_digest_match_exact_stored_bytes(tmp_path):
    snapshot = await collect(tmp_path, GitLabFixture())
    record = snapshot_record(snapshot)
    stored = (tmp_path / "snapshots" / (snapshot.snapshot_id + ".json")).read_bytes()
    assert canonical_json(record).encode() == stored
    assert metadata_sha256(snapshot) == hashlib.sha256(stored).hexdigest()
    assert isinstance(record["sources"], list)
    assert "data" not in record["sources"][0]


@pytest.mark.asyncio
async def test_corrupt_existing_blob_never_produces_new_snapshot_record(tmp_path):
    first = await collect(tmp_path, GitLabFixture())
    blob = tmp_path / "snapshots/blobs" / first.sources[0].sha256
    blob.write_bytes(b"corrupted")
    with pytest.raises(SnapshotError, match="snapshot_storage_error"):
        await collect(tmp_path, GitLabFixture())
    assert len(list((tmp_path / "snapshots").glob("*.json"))) == 1


def test_atomic_write_failure_exposes_no_partial_record_or_staging_file(
    tmp_path, monkeypatch
):
    def fail_fsync(descriptor):
        raise OSError("synthetic-write-failure")

    monkeypatch.setattr(
        "serafima_gitlab.infrastructure.state_files.os.fsync", fail_fsync
    )
    path = tmp_path / "record.json"
    with pytest.raises(OSError):
        with state_directory(tmp_path, ()) as files:
            files.write(path.name, b'{"valid":true}')
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_connection_input_is_strict_and_cancellation_propagates(tmp_path):
    instance = plugin(tmp_path)
    with pytest.raises(ServiceError) as invalid:
        await instance.check_connection({"url": ROOT}, CONTEXT)
    assert invalid.value.code == "bad_request"
    entered = asyncio.Event()

    async def held():
        entered.set()
        await asyncio.Event().wait()

    instance._reader.check_connection = held
    task = asyncio.create_task(instance.check_connection({}, CONTEXT))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await instance.close()
