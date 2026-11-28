"""Unit and mock-HTTP tests for serafima-integration-confluence."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from serafima_plugin_api import CallContext, PackageIdentity, ServiceError

from serafima_confluence.contracts import (
    ConfluenceConfig,
    parse_config,
)
from serafima_confluence.http_client import ConfluenceHttpClient
from serafima_confluence.plugin import create_assistant
from serafima_confluence.service import ConfluenceService

OWNER = PackageIdentity(
    "serafima-integration-confluence",
    "0.1.0",
    "serafima_confluence",
    "editable",
    "f" * 64,
    None,
)
CTX = CallContext("run-conf", "call-conf", None)


def test_confluence_config_and_page_id_extraction() -> None:
    cfg = parse_config(
        {
            "base_url": "https://confluence.example.com/",
            "token_env": "CONF_PAT",
            "default_space": "DEV",
        }
    )
    assert cfg.base_url == "https://confluence.example.com"
    assert cfg.default_space == "DEV"
    with pytest.raises(Exception):
        parse_config({"base_url": "ftp://bad", "token_env": "CONF_PAT"})
    with pytest.raises(Exception):
        parse_config(
            {"base_url": "http://confluence.example.com", "token_env": "CONF_PAT"}
        )
    assert (
        parse_config(
            {"base_url": "http://127.0.0.1:8090/", "token_env": "CONF_PAT"}
        ).base_url
        == "http://127.0.0.1:8090"
    )
    assert (
        parse_config(
            {"base_url": "http://localhost:8090", "token_env": "CONF_PAT"}
        ).base_url
        == "http://localhost:8090"
    )


@pytest.mark.asyncio
async def test_confluence_http_get_only_html_strip_and_search(tmp_path) -> None:
    seen_requests: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.method, request.url.path, str(request.url.query)))
        if request.url.path == "/rest/api/user/current":
            return httpx.Response(200, json={"displayName": "Андрей Истратов"})
        if request.url.path == "/rest/api/content/12345":
            return httpx.Response(
                200,
                json={
                    "id": "12345",
                    "title": "Архитектура релизов",
                    "space": {"key": "DEV"},
                    "version": {"when": "2026-11-27T10:00:00Z"},
                    "body": {
                        "storage": {
                            "value": "<h1>Заголовок</h1><p>Релиз без \u2014 длинного тире.</p><script>bad()</script>"
                        }
                    },
                    "_links": {"webui": "/spaces/DEV/pages/12345"},
                },
            )
        if request.url.path == "/rest/api/content/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "12345",
                            "title": "Архитектура релизов",
                            "space": {"key": "DEV"},
                            "version": {"when": "2026-11-27T10:00:00Z"},
                            "body": {"storage": {"value": "<p>Сводка регламента</p>"}},
                            "_links": {"webui": "/spaces/DEV/pages/12345"},
                        }
                    ]
                },
            )
        return httpx.Response(404, json={})

    cfg = ConfluenceConfig(
        base_url="https://confluence.example.com",
        token_env="CONF_PAT",
        default_space="DEV",
    )
    client = ConfluenceHttpClient(
        cfg, "conf-pat", transport=httpx.MockTransport(handler)
    )
    await client.open()
    try:
        svc = ConfluenceService(cfg, client)
        conn = await svc.check_connection({})
        assert conn["account"] == "Андрей Истратов"

        page = await svc.get_page({"page_id": "12345"})
        assert page["title"] == "Архитектура релизов"
        assert "bad()" not in page["text"]
        assert "\u2014" not in page["text"]
        assert page["url"] == "https://confluence.example.com/spaces/DEV/pages/12345"

        search = await svc.search({"query": 'регламент "релиза"', "limit": 3})
        assert len(search["pages"]) == 1
        assert all(method == "GET" for method, _, _ in seen_requests)
        search_queries = [
            q for _, p, q in seen_requests if p == "/rest/api/content/search"
        ]
        assert search_queries and "body.storage" not in search_queries[0]
        assert svc.connection_status({})["token_configured"] is True

        no_tok_client = ConfluenceHttpClient(cfg, None)
        assert (
            ConfluenceService(cfg, no_tok_client).connection_status({})[
                "token_configured"
            ]
            is False
        )
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_confluence_managed_plugin_tools_and_settings(
    tmp_path, monkeypatch
) -> None:
    conn_dir = tmp_path / "conf-conn"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_CONF_CONN_DIR", str(conn_dir))
    env = SimpleNamespace(
        state_dir=tmp_path / "conf-state",
        instance_id="confluence",
        artifact=OWNER,
    )
    plugin = create_assistant({"connection_dir_env": "TEST_CONF_CONN_DIR"}, env)
    await plugin.open()
    try:
        st0 = await plugin.provides["confluence.connection.status.v1"]({}, CTX)
        assert st0["managed"] is True and st0["configured"] is False

        upd = await plugin.provides["confluence.settings.update.v1"](
            {
                "request_id": "cs-1",
                "expected_resource_revision": "s1",
                "base_url": "https://confluence.example.com",
                "default_space": "TEAM",
            },
            CTX,
        )
        assert upd["resource_revision"] == "s2"
        tok = plugin._connection_store.mutate_token(
            instance_id="confluence",
            capability_sha256="a" * 64,
            request_id="00000000-0000-4000-8000-000000000001",
            expected_revision="c1",
            operation="replace",
            secret="conf-secret-token",
        )
        assert tok["configured"] is True

        st1 = await plugin.provides["confluence.connection.status.v1"]({}, CTX)
        assert st1["configured"] is True and st1["default_space"] == "TEAM"

        tools = await plugin.provides["tools.list.v1"]({"invocation_context": {}}, CTX)
        assert [t["name"] for t in tools["tools"]] == [
            "confluence_page_read",
            "confluence_search",
        ]
        bad_tool = await plugin.provides["tools.call.v1"](
            {
                "name": "confluence_unknown",
                "arguments": {},
                "tool_call_id": "tc-1",
                "invocation_context": {},
            },
            CTX,
        )
        assert bad_tool["code"] == "unknown_tool"

        with pytest.raises(ServiceError) as http_err:
            await plugin.provides["confluence.settings.update.v1"](
                {
                    "request_id": "cs-http",
                    "expected_resource_revision": "s2",
                    "base_url": "http://confluence.example.com",
                },
                CTX,
            )
        assert http_err.value.code == "bad_request"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_confluence_redirect_and_safe_client_rotation() -> None:
    import asyncio

    entered = asyncio.Event()
    release = asyncio.Event()

    class _Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/rest/api/content/302":
                return httpx.Response(
                    302, headers={"location": "https://sso.example.com/login"}
                )
            if request.url.path == "/rest/api/content/1":
                entered.set()
                await release.wait()
                return httpx.Response(
                    200,
                    json={
                        "id": "1",
                        "title": "First",
                        "body": {"storage": {"value": ""}},
                    },
                )
            return httpx.Response(
                200,
                json={"id": "2", "title": "Second", "body": {"storage": {"value": ""}}},
            )

    cfg = ConfluenceConfig(base_url="https://conf-a.example.com", token_env="CONF_PAT")
    client = ConfluenceHttpClient(cfg, "tok", transport=_Transport())
    await client.open()
    try:
        with pytest.raises(ServiceError) as redir:
            await client.get_page("302")
        assert redir.value.code == "confluence_auth_redirect"

        first_task = asyncio.create_task(client.get_page("1"))
        await asyncio.wait_for(entered.wait(), 2)
        client.configure_runtime("https://conf-b.example.com", "tok-2", None)
        second = await client.get_page("2")
        assert second["url"].startswith("https://conf-b.example.com/")
        assert client._retired
        release.set()
        first = await first_task
        assert first["url"].startswith("https://conf-a.example.com/")
        assert not client._retired
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_confluence_records_page_to_memory_best_effort_and_blocks_recall_loop() -> (
    None
):
    from serafima_plugin_sdk.clients.memory import MemoryLedgerClient

    recorded: list[dict] = []
    seen_methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        if request.url.path == "/rest/api/content/501":
            return httpx.Response(
                200,
                json={
                    "id": "501",
                    "title": "Runbook SIG-501",
                    "space": {"key": "OPS"},
                    "version": {"when": "2026-11-28T10:00:00Z"},
                    "body": {
                        "storage": {
                            "value": "<p>Restart worker gracefully before drain.</p>"
                        }
                    },
                    "_links": {"webui": "/spaces/OPS/pages/501"},
                },
            )
        if request.url.path == "/rest/api/content/502":
            return httpx.Response(
                200,
                json={
                    "id": "502",
                    "title": "Recalled note",
                    "space": {"key": "OPS"},
                    "version": {"when": "2026-11-28T10:00:00Z"},
                    "body": {
                        "storage": {
                            "value": "<p>serafima:recall:engine_a_fts5_v1:seq=42 secret</p>"
                        }
                    },
                    "_links": {"webui": "/spaces/OPS/pages/502"},
                },
            )
        return httpx.Response(404, json={})

    async def fake_append(payload: dict, context: CallContext | None) -> dict:
        recorded.append(payload)
        return {
            "unit": {
                "seq": len(recorded),
                "unit_id": f"u-{len(recorded)}",
                "unit_type": payload["unit_type"],
                "occurred_at": 1_700_000_000_000,
                "observed_at": 1_700_000_000_000,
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

    cfg = ConfluenceConfig(
        base_url="https://confluence.example.com",
        token_env="CONF_PAT",
        default_space="OPS",
    )
    client = ConfluenceHttpClient(
        cfg, "conf-pat", transport=httpx.MockTransport(handler)
    )
    await client.open()
    try:
        svc = ConfluenceService(
            cfg, client, memory_ledger=MemoryLedgerClient(append=fake_append)
        )
        page = await svc.get_page({"page_id": "501"}, CTX)
        assert page["page_id"] == "501"
        assert len(recorded) == 1
        assert recorded[0]["source_system"] == "confluence"
        assert recorded[0]["trust_tier"] == "system_of_record"
        assert recorded[0]["provenance"]["source_ref"] == "confluence:OPS:501"
        assert "Restart worker gracefully" in recorded[0]["body_raw"]

        # Feedback-loop marker must not be sent to memory-ledger.
        recalled_page = await svc.get_page({"page_id": "502"}, CTX)
        assert recalled_page["page_id"] == "502"
        assert len(recorded) == 1

        # Failing memory-ledger must not break read-only Confluence access.
        async def failing_append(payload: dict, context: CallContext | None) -> dict:
            raise ServiceError("unavailable", "ledger down", {})

        svc_failing = ConfluenceService(
            cfg, client, memory_ledger=MemoryLedgerClient(append=failing_append)
        )
        page_ok = await svc_failing.get_page({"page_id": "501"}, CTX)
        assert page_ok["title"] == "Runbook SIG-501"
        assert all(method == "GET" for method in seen_methods)
    finally:
        await client.close()
