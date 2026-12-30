"""Compact JSON-RPC 2.0 MCP adapter for stdio and HTTP tool servers."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Literal, cast

import httpx

from serafima_plugin_api import ConfigError, JsonObject

McpTransportKind = Literal["stdio", "http"]
DEFAULT_MCP_TIMEOUT_SECONDS = 5.0
PROTOCOL_VERSION = "2024-11-05"


@dataclass(frozen=True)
class McpServerSpec:
    alias: str
    transport: McpTransportKind
    command: str | None = None
    args: tuple[str, ...] = ()
    url: str | None = None
    timeout_seconds: float = DEFAULT_MCP_TIMEOUT_SECONDS
    tool_prefix: str = ""


def parse_mcp_servers(raw: object) -> tuple[McpServerSpec, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError("mcp_servers должен быть списком")
    specs: list[McpServerSpec] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError("элемент mcp_servers должен быть объектом")
        alias = item.get("alias")
        transport = item.get("transport")
        if not isinstance(alias, str) or not alias.strip() or alias in seen:
            raise ConfigError("некорректный или дублирующийся alias MCP-сервера")
        if transport not in ("stdio", "http"):
            raise ConfigError("transport MCP-сервера должен быть stdio или http")
        timeout_raw = item.get("timeout_seconds", DEFAULT_MCP_TIMEOUT_SECONDS)
        if (
            isinstance(timeout_raw, bool)
            or not isinstance(timeout_raw, (int, float))
            or timeout_raw <= 0
        ):
            raise ConfigError("timeout_seconds MCP-сервера должен быть > 0")
        prefix = item.get("tool_prefix", "")
        if not isinstance(prefix, str):
            raise ConfigError("tool_prefix MCP-сервера должен быть строкой")
        if transport == "stdio":
            command = item.get("command")
            args = item.get("args", [])
            if not isinstance(command, str) or not command.strip():
                raise ConfigError("stdio MCP-сервер требует command")
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                raise ConfigError("args stdio MCP-сервера должен быть списком строк")
            specs.append(
                McpServerSpec(
                    alias=alias,
                    transport="stdio",
                    command=command,
                    args=tuple(args),
                    timeout_seconds=float(timeout_raw),
                    tool_prefix=prefix,
                )
            )
        else:
            url = item.get("url")
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                raise ConfigError("http MCP-сервер требует http(s) url")
            specs.append(
                McpServerSpec(
                    alias=alias,
                    transport="http",
                    url=url,
                    timeout_seconds=float(timeout_raw),
                    tool_prefix=prefix,
                )
            )
        seen.add(alias)
    return tuple(specs)


class McpClient:
    """Fault-isolated JSON-RPC 2.0 MCP client (stdio subprocess or HTTP)."""

    def __init__(self, spec: McpServerSpec) -> None:
        self._spec = spec
        self._proc: asyncio.subprocess.Process | None = None
        self._http: httpx.AsyncClient | None = None
        self._initialized = False
        self._next_id = 1
        self._lock = asyncio.Lock()

    @property
    def spec(self) -> McpServerSpec:
        return self._spec

    async def _ensure_open(self) -> None:
        if self._spec.transport == "http":
            if self._http is None:
                self._http = httpx.AsyncClient(
                    timeout=self._spec.timeout_seconds,
                    trust_env=False,
                )
            return
        if self._proc is None or self._proc.returncode is not None:
            assert self._spec.command is not None
            self._proc = await asyncio.create_subprocess_exec(
                self._spec.command,
                *self._spec.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._initialized = False
        if not self._initialized:
            await self._rpc_locked(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "serafima", "version": "1.0.0"},
                },
            )
            await self._notify_locked("notifications/initialized", {})
            self._initialized = True

    async def _notify_locked(self, method: str, params: JsonObject) -> None:
        if (
            self._spec.transport != "stdio"
            or self._proc is None
            or self._proc.stdin is None
        ):
            return
        payload = json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params},
            ensure_ascii=False,
        )
        self._proc.stdin.write((payload + "\n").encode("utf-8"))
        await self._proc.stdin.drain()

    async def _rpc_locked(self, method: str, params: JsonObject) -> JsonObject:
        req_id = self._next_id
        self._next_id += 1
        envelope = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }
        if self._spec.transport == "http":
            assert self._http is not None and self._spec.url is not None
            resp = await self._http.post(
                self._spec.url,
                json=envelope,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            parsed = resp.json()
        else:
            assert self._proc is not None
            assert self._proc.stdin is not None and self._proc.stdout is not None
            raw = (json.dumps(envelope, ensure_ascii=False) + "\n").encode("utf-8")
            self._proc.stdin.write(raw)
            await self._proc.stdin.drain()
            line = await asyncio.wait_for(
                self._proc.stdout.readline(),
                timeout=self._spec.timeout_seconds,
            )
            if not line:
                raise RuntimeError("MCP stdio server closed stdout")
            parsed = json.loads(line.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise RuntimeError("invalid MCP JSON-RPC response")
        if "error" in parsed:
            raise RuntimeError(f"MCP error: {parsed['error']}")
        result = parsed.get("result")
        if not isinstance(result, dict):
            raise RuntimeError("MCP result must be an object")
        return cast(JsonObject, result)

    async def list_tools(self) -> tuple[list[JsonObject] | None, JsonObject | None]:
        async with self._lock:
            try:
                async with asyncio.timeout(self._spec.timeout_seconds):
                    await self._ensure_open()
                    result = await self._rpc_locked("tools/list", {})
            except TimeoutError:
                return None, {"code": "read_deadline", "area_id": None}
            except (OSError, RuntimeError, ValueError, httpx.HTTPError):
                return None, {
                    "code": "instance_unavailable",
                    "area_id": f"mcp_{self._spec.alias}",
                }
        raw_tools = result.get("tools")
        if not isinstance(raw_tools, list):
            return None, {
                "code": "instance_unavailable",
                "area_id": f"mcp_{self._spec.alias}",
            }
        prefix = self._spec.tool_prefix
        specs: list[JsonObject] = []
        for item in raw_tools:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            name = f"{prefix}{item['name']}" if prefix else cast(str, item["name"])
            desc = item.get("description")
            schema = item.get("inputSchema") or item.get("input_schema")
            specs.append(
                {
                    "name": name,
                    "description": desc if isinstance(desc, str) else name,
                    "input_schema": (
                        cast(JsonObject, schema)
                        if isinstance(schema, dict)
                        else {"type": "object"}
                    ),
                }
            )
        return specs, None

    async def call_tool(self, name: str, arguments: JsonObject) -> JsonObject:
        prefix = self._spec.tool_prefix
        remote_name = (
            name[len(prefix) :] if prefix and name.startswith(prefix) else name
        )
        async with self._lock:
            try:
                async with asyncio.timeout(self._spec.timeout_seconds):
                    await self._ensure_open()
                    result = await self._rpc_locked(
                        "tools/call",
                        {"name": remote_name, "arguments": arguments},
                    )
            except (
                OSError,
                TimeoutError,
                RuntimeError,
                ValueError,
                httpx.HTTPError,
            ) as exc:
                return {
                    "status": "error",
                    "code": "unavailable",
                    "message": f"MCP tool unavailable: {type(exc).__name__}",
                }
        return {
            "status": "ok",
            "content": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
        }

    async def close(self) -> None:
        async with self._lock:
            if self._http is not None:
                await self._http.aclose()
                self._http = None
            if self._proc is not None:
                proc = self._proc
                self._proc = None
                self._initialized = False
                if proc.returncode is None:
                    try:
                        proc.terminate()
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except (ProcessLookupError, TimeoutError):
                        try:
                            proc.kill()
                            await proc.wait()
                        except ProcessLookupError:
                            pass
