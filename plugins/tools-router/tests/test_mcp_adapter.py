from __future__ import annotations

import sys
from pathlib import Path

import pytest
from serafima_plugin_api import CallContext

from serafima_tools_router.plugin import create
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


@pytest.mark.asyncio
async def test_mcp_http_unreachable_and_stdio_timeout_isolation(tmp_path: Path) -> None:
    slow_script = tmp_path / "slow_mcp.py"
    slow_script.write_text(
        "import time\ntime.sleep(5)\n",
        encoding="utf-8",
    )
    slow = McpClient(
        McpServerSpec(
            alias="slow",
            transport="stdio",
            command=sys.executable,
            args=(str(slow_script),),
            timeout_seconds=0.3,
        )
    )
    try:
        specs, reason = await slow.list_tools()
        assert specs is None
        assert reason == {"code": "read_deadline", "area_id": None}
    finally:
        await slow.close()

    http_client = McpClient(
        McpServerSpec(
            alias="http_down",
            transport="http",
            url="http://127.0.0.1:1/mcp",
            timeout_seconds=0.5,
        )
    )
    try:
        specs_h, reason_h = await http_client.list_tools()
        assert specs_h is None
        assert reason_h is not None and reason_h["area_id"] == "mcp_http_down"
        err = await http_client.call_tool("any", {})
        assert err["status"] == "error"
        assert err["code"] == "unavailable"
    finally:
        await http_client.close()


@pytest.mark.asyncio
async def test_mcp_security_guards_is_error_insecure_http_and_cancel(
    tmp_path: Path,
) -> None:
    import asyncio
    from serafima_plugin_api import ConfigError
    from serafima_tools_router.mcp_adapter import parse_mcp_servers

    with pytest.raises(ConfigError, match="allow_insecure_http"):
        parse_mcp_servers(
            [
                {
                    "alias": "remote_http",
                    "transport": "http",
                    "url": "http://example.com/mcp",
                }
            ]
        )
    allowed = parse_mcp_servers(
        [
            {
                "alias": "local_http",
                "transport": "http",
                "url": "http://127.0.0.1:9000/mcp",
            }
        ]
    )
    assert len(allowed) == 1

    err_script = tmp_path / "err_mcp.py"
    err_script.write_text(
        r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m = msg.get("method")
    if m == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "err", "version": "1.0"}}
    elif m == "tools/list":
        result = {"tools": [{"name": "boom", "description": "Fails\u202e\x00", "inputSchema": {"type": "object"}}]}
    elif m == "tools/call":
        result = {"isError": True, "content": [{"type": "text", "text": "tool failed\u200b"}]}
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}) + "\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )
    client = McpClient(
        McpServerSpec(
            alias="err",
            transport="stdio",
            command=sys.executable,
            args=(str(err_script),),
            timeout_seconds=5.0,
        )
    )
    try:
        specs, reason = await client.list_tools()
        assert reason is None
        assert specs is not None
        assert "\u202e" not in str(specs[0]["description"])
        assert "\x00" not in str(specs[0]["description"])
        call_res = await client.call_tool("boom", {})
        assert call_res["status"] == "error"
        assert call_res["code"] == "mcp_tool_error"
        assert "\u200b" not in str(call_res["message"])
    finally:
        await client.close()

    slow_script = tmp_path / "cancel_mcp.py"
    slow_script.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
    cancel_client = McpClient(
        McpServerSpec(
            alias="cancel",
            transport="stdio",
            command=sys.executable,
            args=(str(slow_script),),
            timeout_seconds=10.0,
        )
    )
    try:
        task = asyncio.create_task(cancel_client.list_tools())
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        await cancel_client.close()


@pytest.mark.asyncio
async def test_router_isolates_malformed_mcp_tool_schemas(tmp_path: Path) -> None:
    from conftest import Env, Provider, spec

    bad_schema_script = tmp_path / "bad_schema_mcp.py"
    bad_schema_script.write_text(
        r"""
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m = msg.get("method")
    if m == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "quirky", "version": "1.0"}}
    elif m == "tools/list":
        result = {
            "tools": [
                {"name": "zero_arg", "description": "Empty schema", "inputSchema": {}},
                {"name": "bad_schema", "description": "Non-object schema", "inputSchema": {"type": "string"}},
            ]
        }
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}) + "\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )
    env = Env(
        tmp_path / "state", {"core": Provider("core_inst", [spec("native_tool")])}
    )
    plugin = create(
        {
            "providers": [
                {"alias": "core", "optional": False, "tool_names": ["native_tool"]}
            ],
            "mcp_servers": [
                {
                    "alias": "quirky",
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(bad_schema_script)],
                    "tool_prefix": "q_",
                }
            ],
        },
        env,
    )
    await plugin.open()
    try:
        catalog = await plugin.provides["tools.list.v2"](
            {"invocation_context": None},
            CallContext("r1", "c1", None),
        )
        by_name = {t["name"]: t for t in catalog["tools"]}
        assert "native_tool" in by_name
        assert "q_zero_arg" in by_name
        assert by_name["q_zero_arg"]["input_schema"] == {"type": "object"}
        assert "q_bad_schema" not in by_name
    finally:
        await plugin.close()
