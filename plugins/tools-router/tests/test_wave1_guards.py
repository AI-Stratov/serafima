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
    )
    big = "HEAD-" + ("X" * 15000) + "-TAIL"
    formatted = client._format_output(big)
    assert formatted.startswith("HEAD-")
    assert formatted.endswith("-TAIL")
    assert "microcompact:" in formatted
    saved_files = list(offload_dir.glob("*.txt"))
    assert len(saved_files) == 1
    assert saved_files[0].read_text(encoding="utf-8") == big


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
