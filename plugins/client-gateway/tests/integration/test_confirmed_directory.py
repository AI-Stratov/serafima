from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from serafima_plugin_api import (
    AvailabilitySnapshot,
    CallContext,
    ConfigError,
    ServiceError,
)

from serafima_client_gateway import confirmed
from serafima_client_gateway.confirmed import ConfirmedDirectory
from serafima_client_gateway.confirmed_store import prepare_directory_state

from test_confirmed_directory_store import authority, snapshot, wrapper


class Env:
    instance_id = "ui_gateway"

    def __init__(self, state_dir):
        self.state_dir = state_dir
        self.source_available = False
        self.source_snapshot = snapshot()
        self.assistant_generation = authority()["assistant_generation"]
        self.known = {"chat-a", "main"}
        self.calls = []
        self.hold = None
        self.held = asyncio.Event()
        self.joined = asyncio.Event()
        self.error = None
        self.suppress_cancel = False

    def composition(self):
        bindings = {
            key: "assistant"
            for key in (
                "assistant_ensure",
                "assistant_submit",
                "assistant_cancel",
                "assistant_get",
                "assistant_history",
                "assistant_directory_check",
            )
        }
        bindings["workspace_directory_snapshot"] = "workspace"
        return SimpleNamespace(
            to_json=lambda: {
                "instances": [{"instance_id": "ui_gateway", "bindings": bindings}]
            }
        )

    def availability(self):
        unavailable = {"status": "unavailable", "cleanup": "complete", "cause": None}
        available = {"status": "available", "cleanup": "not_required", "cause": None}
        return AvailabilitySnapshot.from_json(
            {
                "host_epoch": "11111111-1111-4111-8111-111111111111",
                "resource_revision": "ra1",
                "primary_area_id": "main",
                "ready": True,
                "areas": [
                    {"area_id": "main", **available},
                    {
                        "area_id": "works",
                        **(available if self.source_available else unavailable),
                    },
                ],
                "instances": [
                    {"instance_id": name, "area_id": "main", **available}
                    for name in ("assistant", "ui_gateway")
                ]
                + [
                    {
                        "instance_id": "workspace",
                        "area_id": "works",
                        **(available if self.source_available else unavailable),
                    }
                ],
            }
        )

    async def call(self, alias, payload, context=None):
        self.calls.append((alias, payload))
        if alias == "assistant_history":
            return {
                "conversation_id": payload["conversation_id"],
                "entries": [],
                "next_before_entry_seq": None,
            }
        if alias == "workspace_directory_snapshot":
            return self.source_snapshot
        if alias != "assistant_directory_check":
            raise AssertionError("unexpected effect: " + alias)
        if self.error is not None:
            raise self.error
        if self.hold is not None:
            self.held.set()
            try:
                await self.hold.wait()
            except asyncio.CancelledError:
                if not self.suppress_cancel:
                    raise
            finally:
                self.joined.set()
        return {
            "scope_sha256": authority()["scope_sha256"],
            "provider_instance_id": "assistant",
            "assistant_generation": self.assistant_generation,
            "missing_conversation_ids": [
                ref["conversation_id"]
                for ref in payload["conversation_refs"]
                if ref["conversation_id"] not in self.known
            ],
        }


def opened(tmp_path):
    prepare_directory_state(tmp_path, "ui_gateway", authority(), snapshot())
    env = Env(tmp_path)
    source = ConfirmedDirectory(env, authority())
    source.open()
    return source, env


@pytest.mark.asyncio
async def test_cold_unavailable_workspace_uses_only_confirmed_grants_and_public_assistant_check(
    tmp_path,
):
    source, env = opened(tmp_path)
    try:
        result = await source.read()
        assert result.conversation_ids == {"chat-a", "main"}
        await source.authorize("main")
        with pytest.raises(ServiceError) as raised:
            await source.authorize("guessed")
        assert raised.value.code == "not_found"
        assert [alias for alias, _ in env.calls] == ["assistant_directory_check"]
        assert [
            ref["conversation_id"] for ref in env.calls[0][1]["conversation_refs"]
        ] == ["chat-a", "main"]
    finally:
        source.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["generation", "missing"])
async def test_cold_partial_or_foreign_assistant_restore_fails_closed_without_ensure(
    tmp_path, mismatch
):
    source, env = opened(tmp_path)
    if mismatch == "generation":
        env.assistant_generation = "33333333-3333-4333-8333-333333333333"
    else:
        env.known.remove("chat-a")
    with pytest.raises(ConfigError):
        await source.read()
    assert source.failed.is_set()
    source.close()
    with pytest.raises(ConfigError):
        ConfirmedDirectory(env, authority()).open()
    assert {alias for alias, _ in env.calls} == {"assistant_directory_check"}


@pytest.mark.asyncio
async def test_newer_source_does_not_publish_from_read_but_refresh_has_exact_ack(
    tmp_path,
):
    source, env = opened(tmp_path)
    env.source_available = True
    env.source_snapshot = snapshot("ws3", ("chat-a", "chat-b", "main"))
    env.known.add("chat-b")
    try:
        assert (await source.read()).conversation_ids == {"chat-a", "main"}
        assert source.store.read() == snapshot()
        ack = await source.refresh({}, CallContext("run", "call", None))
        assert ack["resource_revision"] == "ws3"
        assert ack["snapshot_sha256"] == env.source_snapshot["snapshot_sha256"]
        assert (await source.read()).conversation_ids == {"chat-a", "chat-b", "main"}
        before = list(env.calls)
        with pytest.raises(ServiceError):
            await source.refresh(
                {"conversation_id": "guessed"}, CallContext("run", "call", None)
            )
        assert env.calls == before
    finally:
        source.close()


@pytest.mark.asyncio
async def test_healthy_but_foreign_source_is_not_treated_as_unavailable(tmp_path):
    source, env = opened(tmp_path)
    env.source_available = True
    value = json.loads(env.source_snapshot["snapshot_json"])
    value["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    env.source_snapshot = wrapper(value)
    with pytest.raises(ConfigError):
        await source.read()
    assert source.failed.is_set()
    source.close()


@pytest.mark.asyncio
async def test_caller_cancel_joins_check_releases_lock_and_allows_healthy_next_read(
    tmp_path,
):
    source, env = opened(tmp_path)
    env.hold = asyncio.Event()
    task = asyncio.create_task(source.read())
    await env.held.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert env.joined.is_set()
    assert not source._lock.locked()
    assert not source.failed.is_set()
    env.hold = None
    assert (await source.read()).conversation_ids == {"chat-a", "main"}
    source.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("suppress", [False, True])
async def test_own_deadline_discards_late_check_and_joins_it(
    tmp_path, monkeypatch, suppress
):
    source, env = opened(tmp_path)
    monkeypatch.setattr(confirmed, "CHECK_SECONDS", 0.02)
    env.hold = asyncio.Event()
    env.suppress_cancel = suppress
    with pytest.raises(ServiceError) as raised:
        await source.read()
    assert raised.value.code == "directory_unavailable"
    assert env.joined.is_set()
    assert not source._checked
    assert not source._lock.locked()
    assert not source.failed.is_set()
    source.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError("owner"), RuntimeError("owner")])
async def test_owner_error_is_not_a_read_deadline(tmp_path, failure):
    source, env = opened(tmp_path)
    env.error = failure
    with pytest.raises(type(failure)) as raised:
        await source.read()
    assert raised.value is failure
    assert not source._lock.locked()
    source.close()


@pytest.mark.asyncio
async def test_post_acquire_deadline_releases_the_actual_lock(tmp_path, monkeypatch):
    source, _ = opened(tmp_path)
    real_loop = asyncio.get_running_loop()
    offset = 0

    class BoundaryLock(asyncio.Lock):
        async def acquire(self):
            nonlocal offset
            result = await super().acquire()
            offset = 100
            return result

    source._lock = BoundaryLock()
    monkeypatch.setattr(
        confirmed.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(time=lambda: real_loop.time() + offset),
    )
    with pytest.raises(ServiceError) as raised:
        await source.read()
    assert raised.value.code == "directory_unavailable"
    assert not source._lock.locked()
    source.close()


@pytest.mark.asyncio
async def test_confirmed_history_dispatch_never_creates_an_assistant_conversation(
    tmp_path,
):
    from serafima_client_gateway.config import ConversationConfig, GatewayConfig
    from serafima_client_gateway.dispatch import DispatchService

    source, env = opened(tmp_path)
    config = GatewayConfig(
        "server-a",
        (ConversationConfig("main", "Main"),),
        "main",
        "127.0.0.1",
        0,
        "TOKEN",
        "CERT",
        "KEY",
    )
    dispatch = DispatchService(
        env,
        config,
        outcomes=True,
        authorize=source.authorize,
        ensure_conversation=False,
    )
    try:
        result = await dispatch.handle(
            {
                "request_id": "history-1",
                "op": "history",
                "conversation_id": "chat-a",
                "before_seq": None,
                "limit": 10,
            },
            None,
        )
        assert result["entries"] == []
        assert [name for name, _ in env.calls] == [
            "assistant_directory_check",
            "assistant_history",
        ]
    finally:
        dispatch.close()
        source.close()
