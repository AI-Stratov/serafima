from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PackageIdentity,
    ServiceError,
    ServiceRef,
    identify_package,
)
from serafima_plugin_sdk import PluginHarness

from serafima_model_openai_compat import plugin as plugin_module
from serafima_model_openai_compat.client import OpenAICompatClient
from serafima_model_openai_compat.plugin import OpenAICompatModelPlugin, create

from conftest import ALIAS, SYSTEM, USER, assemble_sse, data_bytes, text_input

DISTRIBUTION = "serafima-model-openai-compat"
ROOT_PACKAGE = "serafima_model_openai_compat"
TOKEN_ENV = "SERAFIMA_MODEL_TEST_TOKEN"
TOKEN = "canary-secret-token-123"

PLUGIN_CONFIG: JsonObject = {
    "endpoint_url": "http://127.0.0.1:1/v1/chat/completions",
    "model_alias": ALIAS,
    "credential_env": TOKEN_ENV,
    "ca_file": None,
    "connect_timeout_seconds": 15,
    "read_idle_timeout_seconds": 120,
    "request_deadline_seconds": 300,
    "max_concurrent_requests": 2,
    "max_request_bytes": 900000,
    "max_response_bytes": 4194304,
}

AGENT_CONFIG: JsonObject = {
    "max_model_calls": 4,
    "max_tool_calls": 8,
    "max_output_tokens": 512,
}


class FakeEnv:
    instance_id = "model"

    def __init__(self, artifact: PackageIdentity, state_dir: Path) -> None:
        self.artifact = artifact
        self.state_dir = state_dir
        self.events: list[tuple[str, JsonObject, CallContext | None]] = []

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        self.events.append((kind, payload, context))


@pytest.fixture
def artifact() -> PackageIdentity:
    return identify_package(DISTRIBUTION, ROOT_PACKAGE)


def make_plugin(
    artifact: PackageIdentity, tmp_path: Path
) -> tuple[OpenAICompatModelPlugin, FakeEnv]:
    env = FakeEnv(artifact, tmp_path)
    return create(dict(PLUGIN_CONFIG), env), env


def mount_transport(monkeypatch: pytest.MonkeyPatch, body: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    monkeypatch.setattr(
        plugin_module,
        "OpenAICompatClient",
        partial(OpenAICompatClient, transport=httpx.MockTransport(handler)),
    )


def agent_basic_module():
    return pytest.importorskip("serafima_agent_basic")


def test_create_declares_plugin_metadata(
    artifact: PackageIdentity, tmp_path: Path
) -> None:
    plugin, _ = make_plugin(artifact, tmp_path)

    assert plugin.plugin_id == "model-openai-compat"
    assert plugin.api_version == "0.1"
    assert plugin.requires == {}
    assert plugin.optional_requires == {"stream_push": "gateway.ui.push.v1"}
    assert set(plugin.provides) == {
        "model.complete.v0",
        "model.embed.v1",
    }
    assert len(plugin.contributions) == 1
    contribution = plugin.contributions[0]
    assert contribution.kind == "self.docs"
    assert contribution.local_id == "usage"
    assert [(ref.package, ref.path) for ref in contribution.resources] == [
        (ROOT_PACKAGE, "resources/docs/usage.md")
    ]


@pytest.mark.asyncio
async def test_open_close_idempotent(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    mount_transport(monkeypatch, data_bytes("text_stop.sse"))
    plugin, _ = make_plugin(artifact, tmp_path)

    await plugin.open()
    await plugin.open()
    await plugin.close()
    await plugin.close()

    with pytest.raises(ServiceError):
        await plugin.provides["model.complete.v0"](text_input(), _context())


@pytest.mark.asyncio
async def test_complete_round_trip(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    wire = data_bytes("text_stop.sse")
    mount_transport(monkeypatch, wire)
    plugin, env = make_plugin(artifact, tmp_path)
    context = _context()

    await plugin.open()
    try:
        output = await plugin.provides["model.complete.v0"](text_input(), context)
    finally:
        await plugin.close()

    expected = assemble_sse(wire).output
    assert output == expected
    assert output["finish_reason"] == "stop"
    assert [kind for kind, _, _ in env.events] == ["model.request", "model.response"]
    assert all(seen is context for _, _, seen in env.events)
    assert env.events[0][1]["wire_body"]["model"] == ALIAS
    assert env.events[1][1]["http_attempt_started"] == 1
    rendered = json.dumps([payload for _, payload, _ in env.events], ensure_ascii=False)
    assert TOKEN not in rendered
    assert "Authorization" not in rendered


@pytest.mark.asyncio
async def test_open_invalid_config(artifact: PackageIdentity, tmp_path: Path) -> None:
    env = FakeEnv(artifact, tmp_path)
    plugin = create({**PLUGIN_CONFIG, "ca_file": "relative/path.pem"}, env)

    with pytest.raises(ConfigError):
        await plugin.open()


@pytest.mark.asyncio
async def test_open_without_credential_env(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    plugin, _ = make_plugin(artifact, tmp_path)

    with pytest.raises(ConfigError) as exc_info:
        await plugin.open()
    assert TOKEN_ENV in str(exc_info.value)


@pytest.mark.asyncio
async def test_open_rejects_padded_credential_without_value(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, f"{TOKEN}  ")
    plugin, _ = make_plugin(artifact, tmp_path)

    with pytest.raises(ConfigError) as exc_info:
        await plugin.open()
    assert TOKEN not in str(exc_info.value)


@pytest.mark.asyncio
async def test_complete_invalid_input_stays_local(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    mount_transport(monkeypatch, data_bytes("text_stop.sse"))
    plugin, env = make_plugin(artifact, tmp_path)

    await plugin.open()
    try:
        with pytest.raises(ServiceError) as exc_info:
            await plugin.provides["model.complete.v0"](
                {"messages": [{"role": "user", "content": "x"}]}, _context()
            )
    finally:
        await plugin.close()

    assert exc_info.value.code == "bad_request"
    assert env.events == []


@pytest.mark.asyncio
async def test_cancel_mid_stream_propagates(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    first_chunk = json.dumps(
        {
            "id": "c",
            "model": ALIAS,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": "частичный"},
                    "finish_reason": None,
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    first_chunk = b"data: " + first_chunk + b"\n\n"
    read_started = asyncio.Event()

    async def body() -> AsyncIterator[bytes]:
        yield first_chunk
        read_started.set()
        await asyncio.sleep(10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body())

    monkeypatch.setattr(
        plugin_module,
        "OpenAICompatClient",
        partial(OpenAICompatClient, transport=httpx.MockTransport(handler)),
    )
    plugin, env = make_plugin(artifact, tmp_path)
    await plugin.open()
    task = asyncio.create_task(
        plugin.provides["model.complete.v0"](text_input(), _context())
    )
    try:
        await asyncio.wait_for(read_started.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        await plugin.close()

    assert [kind for kind, _, _ in env.events] == ["model.request"]


@pytest.mark.asyncio
async def test_agent_basic_composition(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    agent_basic = agent_basic_module()
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    wire = data_bytes("text_stop.sse")
    mount_transport(monkeypatch, wire)
    plugin, env = make_plugin(artifact, tmp_path)
    await plugin.open()
    try:
        agent_artifact = PackageIdentity(
            distribution="serafima-agent-basic",
            version="0.1.0",
            root_package="serafima_agent_basic",
            source_kind="editable",
            code_sha256="0" * 64,
            wheel_sha256=None,
        )

        async def model_stub(
            ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
        ) -> JsonObject:
            return await plugin.provides["model.complete.v0"](
                payload, context or _context()
            )

        async def empty_tools(
            ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
        ) -> JsonObject:
            return {"tools": [], "providers": []}

        async def no_tool_call(
            ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
        ) -> JsonObject:
            raise ServiceError("unsupported", "инструменты не ожидаются", {})

        async with PluginHarness(
            agent_basic.create_available,
            dict(AGENT_CONFIG),
            "agent",
            tmp_path / "agent",
            agent_artifact,
            stubs={
                "model": model_stub,
                "tools_list": empty_tools,
                "tools_call": no_tool_call,
            },
        ) as agent:
            result = await agent.invoke(
                "agent.execute.v1",
                {
                    "messages": [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": USER},
                    ],
                    "invocation_context": None,
                },
                _context(),
            )
    finally:
        await plugin.close()

    expected = assemble_sse(wire).output
    assert result["text"] == expected["message"]["content"]
    assert result["model_calls"] == 1
    assert result["tool_calls"] == 0
    assert result["appended_messages"] == [expected["message"]]
    assert [kind for kind, _, _ in env.events] == ["model.request", "model.response"]


def _context() -> CallContext:
    return CallContext(run_id="run-1", call_id="call-1", parent_call_id=None)


@pytest.mark.asyncio
async def test_stream_push_bound_and_error_isolation(
    monkeypatch: pytest.MonkeyPatch, artifact: PackageIdentity, tmp_path: Path
) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    mount_transport(monkeypatch, data_bytes("text_stop.sse"))
    plugin, env = make_plugin(artifact, tmp_path)
    pushes: list[tuple[str, JsonObject]] = []
    fail_push = False

    def has_binding(alias: str) -> bool:
        return alias == "stream_push"

    async def call(
        alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        if fail_push:
            raise ServiceError("unavailable", "gateway down", {})
        pushes.append((alias, payload))
        return {"status": "ok"}

    env.has_binding = has_binding  # type: ignore[attr-defined]
    env.call = call  # type: ignore[attr-defined]
    await plugin.open()
    try:
        payload = text_input()
        payload["stream_target"] = {"conversation_id": "conv-1", "turn_id": "turn-1"}
        out = await plugin.provides["model.complete.v0"](payload, _context())
        assert out["finish_reason"] == "stop"
        assert len(pushes) >= 2
        assert pushes[0][0] == "stream_push"
        assert pushes[0][1]["topic"] == "text.stream"
        first_body = pushes[0][1]["payload"]
        last_body = pushes[-1][1]["payload"]
        assert isinstance(first_body, dict) and first_body["reset"] is True
        assert isinstance(last_body, dict) and last_body["done"] is True

        fail_push = True
        out2 = await plugin.provides["model.complete.v0"](payload, _context())
        assert out2["finish_reason"] == "stop"
    finally:
        await plugin.close()
