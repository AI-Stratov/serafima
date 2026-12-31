"""Fault-isolated MCP client adapter built on the official mcp SDK."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from collections.abc import Iterable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlparse

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from serafima_plugin_api import ConfigError, JsonObject
from serafima_plugin_sdk.connection_store import LOOPBACK_HTTP_HOSTS
from serafima_plugin_sdk.contracts.memory import sanitize_memory_text

McpTransportKind = Literal["stdio", "http"]
DEFAULT_MCP_TIMEOUT_SECONDS = 5.0
MAX_MCP_DESC_CHARS = 2000
MAX_MCP_TOOL_OUTPUT_CHARS = 65536
MICROCOMPACT_THRESHOLD_CHARS = 12000
MICROCOMPACT_HEAD_CHARS = 4000
MICROCOMPACT_TAIL_CHARS = 2000
_MCP_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}\Z")
_MUTATING_PREFIXES = (
    "write_",
    "edit_",
    "create_",
    "delete_",
    "remove_",
    "update_",
    "post_",
    "send_",
    "exec",
    "run_",
    "bash",
    "shell",
    "apply_",
    "workspace_write",
    "workspace_edit",
    "workspace_run",
)


_FILE_READ_TOOL_NAMES = frozenset(
    {
        "read_file",
        "read_text_file",
        "read_multiple_files",
        "view_file",
        "file_read",
        "cat_file",
        "open_file",
    }
)
_FILE_READ_TOOL_SUFFIXES = (
    "_read_file",
    "_read_text_file",
    "_read_multiple_files",
    "_view_file",
    "_file_read",
)


def has_file_read_tool(tool_names: Iterable[str]) -> bool:
    for name in tool_names:
        lower = name.lower()
        if lower in _FILE_READ_TOOL_NAMES or lower.endswith(_FILE_READ_TOOL_SUFFIXES):
            return True
    return False


def _extract_mcp_result_text(result: object) -> str:
    content = (
        result.get("content")
        if isinstance(result, dict)
        else getattr(result, "content", None)
    )
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    parts.append(block["text"])
                else:
                    parts.append(
                        json.dumps(block, ensure_ascii=False, separators=(",", ":"))
                    )
            elif getattr(block, "type", None) == "text" and isinstance(
                getattr(block, "text", None), str
            ):
                parts.append(cast(str, getattr(block, "text")))
            elif hasattr(block, "model_dump"):
                dumped = block.model_dump(mode="json", exclude_none=True)
                parts.append(
                    json.dumps(dumped, ensure_ascii=False, separators=(",", ":"))
                )
            else:
                parts.append(str(block))
    nonempty = [part for part in parts if part]
    if nonempty:
        return "\n".join(nonempty)
    structured = (
        result.get("structuredContent")
        if isinstance(result, dict)
        else getattr(result, "structuredContent", None)
    )
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False, separators=(",", ":"))
    return ""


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
        if (
            not isinstance(alias, str)
            or not _MCP_ALIAS_RE.fullmatch(alias)
            or alias in seen
        ):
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
            parsed_url = urlparse(url)
            allow_insecure = bool(item.get("allow_insecure_http", False))
            if (
                parsed_url.scheme == "http"
                and (parsed_url.hostname or "").lower() not in LOOPBACK_HTTP_HOSTS
                and not allow_insecure
            ):
                raise ConfigError(
                    "небезопасный http:// MCP URL запрещён без allow_insecure_http=true"
                )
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


type _RequestItem = tuple[str, Any, asyncio.Future[Any]]


class McpClient:
    """MCP client isolating anyio cancel scopes in a dedicated owner task."""

    def __init__(
        self,
        spec: McpServerSpec,
        *,
        offload_dir: Path | None = None,
        microcompact: bool = True,
        file_read_available: bool | None = None,
    ) -> None:
        self._spec = spec
        self._queue: asyncio.Queue[_RequestItem] | None = None
        self._worker: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._offload_dir = offload_dir
        self._microcompact = microcompact
        self._file_read_available = file_read_available
        self._tool_annotations: dict[str, dict[str, bool]] = {}
        self._tool_names: set[str] = set()

    def set_file_read_available(self, available: bool) -> None:
        self._file_read_available = available

    @property
    def spec(self) -> McpServerSpec:
        return self._spec

    def is_mutating_tool(self, name: str) -> bool:
        prefix = self._spec.tool_prefix
        remote_name = (
            name[len(prefix) :] if prefix and name.startswith(prefix) else name
        )
        ann = self._tool_annotations.get(name) or self._tool_annotations.get(
            remote_name
        )
        if ann:
            if ann.get("readOnlyHint") is True:
                return False
            if ann.get("destructiveHint") is True or ann.get("readOnlyHint") is False:
                return True
        lower = remote_name.lower()
        return any(lower.startswith(item) for item in _MUTATING_PREFIXES)

    def _ensure_worker_locked(self) -> asyncio.Queue[_RequestItem]:
        if self._worker is None or self._worker.done() or self._queue is None:
            queue: asyncio.Queue[_RequestItem] = asyncio.Queue()
            self._queue = queue
            self._worker = asyncio.create_task(
                self._session_worker(queue),
                name=f"mcp-client-{self._spec.alias}",
            )
        return self._queue

    async def _session_worker(self, queue: asyncio.Queue[_RequestItem]) -> None:
        active_future: asyncio.Future[Any] | None = None
        try:
            async with AsyncExitStack() as stack:
                if self._spec.transport == "stdio":
                    assert self._spec.command is not None
                    errlog = stack.enter_context(
                        open(os.devnull, "w", encoding="utf-8")
                    )
                    params = StdioServerParameters(
                        command=self._spec.command,
                        args=list(self._spec.args),
                    )
                    read, write = await stack.enter_async_context(
                        stdio_client(params, errlog=errlog)
                    )
                else:
                    assert self._spec.url is not None
                    http_client = await stack.enter_async_context(
                        httpx.AsyncClient(
                            timeout=self._spec.timeout_seconds,
                            trust_env=False,
                            follow_redirects=False,
                            max_redirects=0,
                            transport=httpx.AsyncHTTPTransport(retries=0),
                        )
                    )
                    read, write, _ = await stack.enter_async_context(
                        streamable_http_client(
                            url=self._spec.url,
                            http_client=http_client,
                        )
                    )
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                while True:
                    op, payload, future = await queue.get()
                    active_future = future
                    if op == "close":
                        if not future.done():
                            future.set_result(None)
                        active_future = None
                        break
                    if op == "list_tools":
                        res = await session.list_tools()
                        if not future.done():
                            future.set_result(res)
                    elif op == "call_tool":
                        tool_name, arguments, dispatch_state = payload
                        dispatch_state["dispatched"] = True
                        res = await session.call_tool(tool_name, arguments)
                        if not future.done():
                            future.set_result(res)
                    else:
                        if not future.done():
                            future.set_exception(
                                RuntimeError(f"unsupported mcp op: {op}")
                            )
                    active_future = None
        except asyncio.CancelledError:
            if active_future is not None and not active_future.done():
                active_future.cancel()
            _drain_queue_error(queue, RuntimeError("MCP session cancelled"))
            raise
        except BaseException as exc:
            if active_future is not None and not active_future.done():
                active_future.set_exception(exc)
            _drain_queue_error(queue, exc)

    async def _reset_worker_locked(self) -> None:
        worker = self._worker
        queue = self._queue
        self._worker = None
        self._queue = None
        if worker is None:
            return
        if not worker.done() and queue is not None:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[Any] = loop.create_future()
            queue.put_nowait(("close", None, fut))
            try:
                await asyncio.wait_for(asyncio.shield(worker), timeout=1.0)
                return
            except (TimeoutError, asyncio.CancelledError):
                pass
        if not worker.done():
            worker.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(worker), timeout=2.0)
        except TimeoutError:
            pass
        except asyncio.CancelledError:
            if not worker.cancelled():
                raise
        except Exception:
            pass

    async def _request_locked(self, op: str, payload: Any) -> Any:
        loop = asyncio.get_running_loop()
        queue = self._ensure_worker_locked()
        future: asyncio.Future[Any] = loop.create_future()
        queue.put_nowait((op, payload, future))
        return await future

    async def list_tools(self) -> tuple[list[JsonObject] | None, JsonObject | None]:
        async with self._lock:
            try:
                async with asyncio.timeout(self._spec.timeout_seconds):
                    result = await self._request_locked("list_tools", None)
            except TimeoutError:
                await self._reset_worker_locked()
                return None, {"code": "read_deadline", "area_id": None}
            except asyncio.CancelledError:
                await self._reset_worker_locked()
                raise
            except Exception:
                await self._reset_worker_locked()
                return None, {
                    "code": "instance_unavailable",
                    "area_id": f"mcp_{self._spec.alias}",
                }
        raw_tools = getattr(result, "tools", None)
        if not isinstance(raw_tools, list):
            return None, {
                "code": "instance_unavailable",
                "area_id": f"mcp_{self._spec.alias}",
            }
        prefix = self._spec.tool_prefix
        specs: list[JsonObject] = []
        discovered_names: set[str] = set()
        for item in raw_tools:
            raw_name = getattr(item, "name", None)
            if not isinstance(raw_name, str) or not raw_name:
                continue
            name = f"{prefix}{raw_name}" if prefix else raw_name
            discovered_names.add(name)
            discovered_names.add(raw_name)
            desc = getattr(item, "description", None)
            clean_desc = (
                sanitize_memory_text(desc, MAX_MCP_DESC_CHARS)
                if isinstance(desc, str)
                else name
            )
            schema = getattr(item, "inputSchema", None)
            if isinstance(schema, dict):
                input_schema = dict(schema)
                if not input_schema:
                    input_schema = {"type": "object"}
            else:
                input_schema = {"type": "object"}
            annotations_raw = getattr(item, "annotations", None)
            ann_map: dict[str, bool] = {}
            if annotations_raw is not None:
                for key in ("readOnlyHint", "destructiveHint", "idempotentHint"):
                    val = (
                        annotations_raw.get(key)
                        if isinstance(annotations_raw, dict)
                        else getattr(annotations_raw, key, None)
                    )
                    if type(val) is bool:
                        ann_map[key] = val
            if ann_map:
                self._tool_annotations[name] = ann_map
                self._tool_annotations[raw_name] = ann_map
            specs.append(
                {
                    "name": name,
                    "description": clean_desc or name,
                    "input_schema": cast(JsonObject, input_schema),
                }
            )
        self._tool_names = discovered_names
        return specs, None

    def _format_output(
        self,
        serialized: str,
        *,
        allow_file_offload_hint: bool | None = None,
    ) -> str:
        clean = sanitize_memory_text(
            serialized, max(len(serialized), MAX_MCP_TOOL_OUTPUT_CHARS)
        )
        if self._microcompact and len(clean) > MICROCOMPACT_THRESHOLD_CHARS:
            out_path: Path | None = None
            if self._offload_dir is not None:
                self._offload_dir.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]
                out_path = self._offload_dir / f"{digest}.txt"
                out_path.write_text(clean, encoding="utf-8")
            omitted = len(clean) - MICROCOMPACT_HEAD_CHARS - MICROCOMPACT_TAIL_CHARS
            if omitted > 0:
                if allow_file_offload_hint is not None:
                    can_read_files = allow_file_offload_hint
                elif self._file_read_available is not None:
                    can_read_files = self._file_read_available
                else:
                    can_read_files = (
                        self._spec.transport == "stdio"
                        and has_file_read_tool(self._tool_names)
                    )
                if can_read_files and out_path is not None:
                    notice = (
                        f"\n...[microcompact: omitted {omitted} chars; "
                        f"full output saved to {out_path}]...\n"
                    )
                else:
                    notice = (
                        f"\n...[microcompact: omitted {omitted} chars; "
                        "refine query filters or paginate to narrow results]...\n"
                    )
                return (
                    clean[:MICROCOMPACT_HEAD_CHARS]
                    + notice
                    + clean[-MICROCOMPACT_TAIL_CHARS:]
                )
        if len(clean) > MAX_MCP_TOOL_OUTPUT_CHARS:
            omitted = len(clean) - MICROCOMPACT_HEAD_CHARS - MICROCOMPACT_TAIL_CHARS
            return (
                clean[:MICROCOMPACT_HEAD_CHARS]
                + f"\n...[truncated {omitted} chars]...\n"
                + clean[-MICROCOMPACT_TAIL_CHARS:]
            )
        return clean

    async def call_tool(
        self,
        name: str,
        arguments: JsonObject,
        *,
        allow_file_offload_hint: bool | None = None,
    ) -> JsonObject:
        prefix = self._spec.tool_prefix
        remote_name = (
            name[len(prefix) :] if prefix and name.startswith(prefix) else name
        )
        dispatch_state = {"dispatched": False}
        async with self._lock:
            try:
                async with asyncio.timeout(self._spec.timeout_seconds):
                    result = await self._request_locked(
                        "call_tool", (remote_name, arguments, dispatch_state)
                    )
            except asyncio.CancelledError:
                await self._reset_worker_locked()
                raise
            except (
                TimeoutError,
                httpx.ReadTimeout,
                httpx.WriteTimeout,
                httpx.RemoteProtocolError,
            ):
                await self._reset_worker_locked()
                if dispatch_state["dispatched"]:
                    return {
                        "status": "error",
                        "code": "ambiguous_execution_timeout",
                        "execution_state": "ambiguous_execution_timeout",
                        "message": (
                            "MCP tool call timed out or failed in flight; remote side effect "
                            "outcome is unknown. Verify state via read-back before retrying."
                        ),
                    }
                return {
                    "status": "error",
                    "code": "unavailable",
                    "execution_state": "rejected_before_execution",
                    "message": "MCP tool unavailable before execution: TimeoutError",
                }
            except Exception as exc:
                await self._reset_worker_locked()
                if dispatch_state["dispatched"]:
                    return {
                        "status": "error",
                        "code": "ambiguous_execution_timeout",
                        "execution_state": "ambiguous_execution_timeout",
                        "message": (
                            f"MCP tool call failed after dispatch ({type(exc).__name__}); "
                            "remote side effect outcome is unknown. Verify state via read-back before retrying."
                        ),
                    }
                return {
                    "status": "error",
                    "code": "unavailable",
                    "execution_state": "rejected_before_execution",
                    "message": f"MCP tool unavailable before execution: {type(exc).__name__}",
                }
        serialized = _extract_mcp_result_text(result)
        clean_content = self._format_output(
            serialized, allow_file_offload_hint=allow_file_offload_hint
        )
        if getattr(result, "isError", False) is True:
            return {
                "status": "error",
                "code": "mcp_tool_error",
                "execution_state": "failed_during_execution",
                "message": clean_content or "MCP tool returned an error",
            }
        return {
            "status": "ok",
            "content": clean_content,
        }

    async def close(self) -> None:
        async with self._lock:
            await self._reset_worker_locked()


def _drain_queue_error(queue: asyncio.Queue[_RequestItem], exc: BaseException) -> None:
    while not queue.empty():
        try:
            _, _, future = queue.get_nowait()
        except asyncio.QueueEmpty:
            break
        if not future.done():
            future.set_exception(exc)
