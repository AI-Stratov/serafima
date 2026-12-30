from __future__ import annotations

import sys
from pathlib import Path

import pytest
from serafima_plugin_api import CallContext

from serafima_tools_router.available import create
from serafima_tools_router.mcp_adapter import McpClient, McpServerSpec

MOCK_MCP_SERVER = r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method = msg.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "mock", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "echo_note", "description": "Echo text", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]}
    elif method == "tools/call":
        args = msg.get("params", {}).get("arguments", {})
        result = {"content": [{"type": "text", "text": "echo:" + str(args.get("text", ""))}]}
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}) + "\n")
    sys.stdout.flush()
"""


@pytest.mark.asyncio
async def test_mcp_stdio_roundtrip_and_fault_isolation(tmp_path: Path) -> None:
    server_script = tmp_path / "mock_mcp.py"
    server_script.write_text(MOCK_MCP_SERVER, encoding="utf-8")

    client = McpClient(
        McpServerSpec(
            alias="mock",
            transport="stdio",
            command=sys.executable,
            args=(str(server_script),),
            timeout_seconds=5.0,
            tool_prefix="mcp_",
        )
    )
    try:
        specs, reason = await client.list_tools()
        assert reason is None
        assert specs is not None and specs[0]["name"] == "mcp_echo_note"

        call_res = await client.call_tool("mcp_echo_note", {"text": "hello"})
        assert call_res["status"] == "ok"
        assert "echo:hello" in str(call_res["content"])
    finally:
        await client.close()

    broken = McpClient(
        McpServerSpec(
            alias="broken",
            transport="stdio",
            command="/nonexistent/mcp-binary-xyz",
            timeout_seconds=1.0,
        )
    )
    try:
        specs_b, reason_b = await broken.list_tools()
        assert specs_b is None
        assert reason_b is not None and reason_b["code"] == "instance_unavailable"
        err_res = await broken.call_tool("anything", {})
        assert err_res["status"] == "error"
        assert err_res["code"] == "unavailable"
    finally:
        await broken.close()


@pytest.mark.asyncio
async def test_available_router_merges_mcp_and_isolates_failure(tmp_path: Path) -> None:
    from conftest import Env, Provider, spec

    server_script = tmp_path / "mock_mcp.py"
    server_script.write_text(MOCK_MCP_SERVER, encoding="utf-8")

    env = Env(
        tmp_path / "state", {"core": Provider("core_inst", [spec("native_tool")])}
    )
    config = {
        "providers": [
            {"alias": "core", "optional": False, "tool_names": ["native_tool"]}
        ],
        "mcp_servers": [
            {
                "alias": "mock",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(server_script)],
                "tool_prefix": "ext_",
            },
            {
                "alias": "down",
                "transport": "stdio",
                "command": "/nonexistent/mcp-down",
                "timeout_seconds": 1.0,
            },
        ],
    }
    plugin = create(config, env)
    await plugin.open()
    try:
        catalog = await plugin.provides["tools.list.v2"](
            {"invocation_context": None},
            CallContext("r1", "c1", None),
        )
        names = [t["name"] for t in catalog["tools"]]
        assert "native_tool" in names
        assert "ext_echo_note" in names
        by_id = {p["provider_instance_id"]: p["status"] for p in catalog["providers"]}
        assert by_id["mcp_mock"] == "available"
        assert by_id["mcp_down"] == "unavailable"

        res = await plugin.provides["tools.call.v1"](
            {
                "name": "ext_echo_note",
                "arguments": {"text": "world"},
                "tool_call_id": "tc-mcp-1",
                "invocation_context": None,
            },
            CallContext("r1", "c2", None),
        )
        assert res["status"] == "ok"
        assert "echo:world" in str(res["content"])
    finally:
        await plugin.close()
