"""Tests for ToolIdempotencyGuard, intent gating, and microcompact output offloading."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from serafima_plugin_api import CallContext

from serafima_tools_router.idempotency import ToolIdempotencyGuard, make_tool_intent_key
from serafima_tools_router.mcp_adapter import McpClient, McpServerSpec
from serafima_tools_router.services import RouterServices, parse_providers


def test_parse_providers_allows_empty_with_mcp() -> None:
    providers = parse_providers(
        {
            "providers": [],
            "mcp_servers": [
                {
                    "alias": "ws",
                    "transport": "stdio",
                    "command": "python3",
                    "args": ["-m", "workspace_mcp"],
                }
            ],
        }
    )
    assert providers == ()


def test_tool_idempotency_guard_dedupes_and_blocks_after_ambiguous_timeout(
    tmp_path: Path,
) -> None:
    guard = ToolIdempotencyGuard(tmp_path / "idem.sqlite3")
    try:
        key = make_tool_intent_key(
            scope_id="turn-1",
            tool_name="workspace_write_file",
            arguments={"path": "a.txt", "content": "hi"},
        )
        assert guard.reserve(key, "workspace_write_file") == ("execute", None)
        guard.record_ambiguous(key)
        assert guard.reserve(key, "workspace_write_file") == (
            "blocked_ambiguous",
            None,
        )

        key2 = make_tool_intent_key(
            scope_id="turn-1",
            tool_name="workspace_write_file",
            arguments={"path": "b.txt", "content": "ok"},
        )
        assert guard.reserve(key2, "workspace_write_file") == ("execute", None)
        guard.record_success(key2, {"status": "ok", "content": "saved"})
        assert guard.reserve(key2, "workspace_write_file") == (
            "cached",
            {"status": "ok", "content": "saved"},
        )
    finally:
        guard.close()


def test_mcp_microcompact_offloads_large_output_with_head_tail(tmp_path: Path) -> None:
    offload_dir = tmp_path / "tool-outputs"
    client = McpClient(
        McpServerSpec(
            alias="ws",
            transport="stdio",
            command="python3",
            args=(),
        ),
        offload_dir=offload_dir,
        microcompact=True,
        file_read_available=True,
    )
    big = "HEAD-" + ("X" * 15000) + "-TAIL"
    formatted = client._format_output(big)
    assert formatted.startswith("HEAD-")
    assert formatted.endswith("-TAIL")
    assert "microcompact:" in formatted
    assert "full output saved to" in formatted
    saved_files = list(offload_dir.glob("*.txt"))
    assert len(saved_files) == 1
    assert saved_files[0].read_text(encoding="utf-8") == big
    assert str(saved_files[0]) in formatted


def test_mcp_microcompact_hides_file_path_without_file_read_capability(
    tmp_path: Path,
) -> None:
    offload_dir = tmp_path / "tool-outputs"
    client = McpClient(
        McpServerSpec(
            alias="api",
            transport="http",
            url="http://127.0.0.1:9000/mcp",
        ),
        offload_dir=offload_dir,
        microcompact=True,
        file_read_available=False,
    )
    big = "HEAD-" + ("Y" * 15000) + "-TAIL"
    formatted = client._format_output(big)
    assert formatted.startswith("HEAD-")
    assert formatted.endswith("-TAIL")
    assert "microcompact:" in formatted
    assert "paginate" in formatted
    assert str(offload_dir) not in formatted
    assert "saved to" not in formatted.lower()
    assert "file" not in formatted.lower()
    assert ".txt" not in formatted.lower()


@pytest.mark.asyncio
async def test_mcp_call_tool_avoids_duplicating_structured_content() -> None:
    from mcp.types import CallToolResult, TextContent

    client = McpClient(
        McpServerSpec(
            alias="suite",
            transport="http",
            url="http://127.0.0.1:9000/mcp",
        ),
        microcompact=True,
    )
    payload_text = '{"ok":true,"items":[1,2]}'
    fake_result = CallToolResult(
        content=[TextContent(type="text", text=payload_text)],
        structuredContent={"ok": True, "items": [1, 2]},
    )

    async def fake_request(op: str, payload: object) -> CallToolResult:
        assert op == "call_tool"
        return fake_result

    client._request_locked = fake_request  # type: ignore[method-assign]
    res = await client.call_tool("fetch_items", {})
    assert res == {"status": "ok", "content": payload_text}
    assert "structuredContent" not in str(res["content"])
    assert '\\"ok\\"' not in str(res["content"])

    fallback_result = CallToolResult(
        content=[],
        structuredContent={"ok": True, "items": [3]},
    )

    async def fake_fallback(op: str, payload: object) -> CallToolResult:
        assert op == "call_tool"
        return fallback_result

    client._request_locked = fake_fallback  # type: ignore[method-assign]
    res_fb = await client.call_tool("fetch_items", {})
    assert res_fb == {"status": "ok", "content": '{"ok":true,"items":[3]}'}


@pytest.mark.asyncio
async def test_router_blocks_mutating_mcp_without_intent_ledger(
    tmp_path: Path,
) -> None:
    env = SimpleNamespace(
        instance_id="tools",
        state_dir=tmp_path / "state",
        composition=lambda: SimpleNamespace(
            to_json=lambda: {"instances": [{"instance_id": "tools", "bindings": {}}]}
        ),
        availability=lambda: SimpleNamespace(
            to_json=lambda: {"instances": [], "areas": []}
        ),
    )
    services = RouterServices((), env, gate_mode="intent_ledger")
    called = False

    class FakeMcp:
        def is_mutating_tool(self, name: str) -> bool:
            return name == "post_comment"

        async def call_tool(self, name: str, arguments: dict) -> dict:
            nonlocal called
            called = True
            return {"status": "ok", "content": "posted"}

    services._mcp_routes["post_comment"] = FakeMcp()  # type: ignore[assignment]
    res = await services.call(
        {
            "name": "post_comment",
            "arguments": {"target": "https://git.example/org/repo/-/merge_requests/9"},
            "tool_call_id": "tc-1",
            "invocation_context": {"taint": {"tainted": True, "sources": ["email"]}},
        },
        CallContext("r1", "c1", None),
    )
    assert res["status"] == "error"
    assert res["code"] == "rejected_before_execution"
    assert res["execution_state"] == "rejected_before_execution"
    assert called is False
