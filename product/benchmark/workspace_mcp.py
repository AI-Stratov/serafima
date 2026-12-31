"""Autonomous local stdio MCP server scoped strictly to a benchmark workspace."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

_MAX_READ_CHARS = 65536
_MAX_SHELL_OUTPUT_CHARS = 32768
_MAX_SHELL_TIMEOUT = 120
_OFFLINE_PACKAGE_MANAGER_ENV: dict[str, str] = {
    "npm_config_offline": "true",
    "npm_config_fetch_retries": "0",
    "npm_config_fetch_timeout": "3000",
    "PIP_NO_INDEX": "1",
    "PIP_RETRIES": "0",
    "PIP_DEFAULT_TIMEOUT": "3",
}


def _resolve_in_workspace(root: Path, raw_path: str) -> Path:
    if not raw_path or "\0" in raw_path:
        raise ValueError("Invalid path")
    candidate = Path(raw_path)
    resolved = (
        candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    )
    if resolved != root and not resolved.is_relative_to(root):
        raise ValueError(f"Path escapes workspace root: {raw_path}")
    return resolved


def _cap_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    omitted = len(text) - limit
    return f"{text[:head]}\n...[truncated {omitted} chars]...\n{text[-tail:]}"


def create_server(workspace_root: Path, *, offline: bool = True) -> FastMCP:
    root = workspace_root.resolve()
    if not root.is_dir():
        raise ValueError(f"Workspace directory does not exist: {root}")

    mcp = FastMCP("serafima-workspace")

    @mcp.tool(
        name="workspace_read_file",
        description="Read a UTF-8 text file inside the workspace (1-indexed inclusive lines).",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def workspace_read_file(
        path: str, start_line: int = 1, end_line: int | None = None
    ) -> str:
        target = _resolve_in_workspace(root, path)
        if not target.is_file():
            raise ValueError(f"File not found: {path}")
        if start_line < 1:
            raise ValueError("start_line must be >= 1")
        if end_line is not None and end_line < start_line:
            raise ValueError("end_line must be >= start_line")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        slice_end = len(lines) if end_line is None else min(len(lines), end_line)
        selected = [
            f"{idx}: {lines[idx - 1]}"
            for idx in range(start_line, slice_end + 1)
            if idx <= len(lines)
        ]
        return _cap_text("\n".join(selected), _MAX_READ_CHARS)

    @mcp.tool(
        name="workspace_list_dir",
        description="List files and directories under a path inside the workspace.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def workspace_list_dir(path: str = ".", max_entries: int = 200) -> str:
        target = _resolve_in_workspace(root, path)
        if not target.is_dir():
            raise ValueError(f"Directory not found: {path}")
        cap = max(1, min(1000, max_entries))
        entries: list[str] = []
        for item in sorted(target.iterdir(), key=lambda p: p.name):
            rel = item.relative_to(root).as_posix()
            entries.append(f"{rel}/" if item.is_dir() else rel)
            if len(entries) >= cap:
                break
        return json.dumps({"entries": entries}, ensure_ascii=False)

    @mcp.tool(
        name="workspace_search_files",
        description="Search for a regex or literal pattern across text files inside the workspace.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    )
    def workspace_search_files(
        pattern: str, path: str = ".", max_matches: int = 100
    ) -> str:
        target = _resolve_in_workspace(root, path)
        cap = max(1, min(500, max_matches))
        try:
            regex = re.compile(pattern)
        except re.error:
            regex = re.compile(re.escape(pattern))
        matches: list[dict[str, object]] = []
        candidates = [target] if target.is_file() else sorted(target.rglob("*"))
        for file_path in candidates:
            if not file_path.is_file() or file_path.is_symlink():
                continue
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            rel = file_path.relative_to(root).as_posix()
            for lineno, line in enumerate(content.splitlines(), start=1):
                if regex.search(line):
                    matches.append({"path": rel, "line": lineno, "text": line[:240]})
                    if len(matches) >= cap:
                        return json.dumps({"matches": matches}, ensure_ascii=False)
        return json.dumps({"matches": matches}, ensure_ascii=False)

    @mcp.tool(
        name="workspace_write_file",
        description="Write UTF-8 text content to a file inside the workspace, creating parent dirs.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    def workspace_write_file(path: str, content: str) -> str:
        target = _resolve_in_workspace(root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return json.dumps(
            {
                "written": True,
                "path": target.relative_to(root).as_posix(),
                "bytes": len(content.encode("utf-8")),
            },
            ensure_ascii=False,
        )

    @mcp.tool(
        name="workspace_edit_file",
        description="Replace an exact substring in a UTF-8 file inside the workspace.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    )
    def workspace_edit_file(path: str, old_text: str, new_text: str) -> str:
        target = _resolve_in_workspace(root, path)
        if not target.is_file():
            raise ValueError(f"File not found: {path}")
        if not old_text:
            raise ValueError("old_text must be non-empty")
        text = target.read_text(encoding="utf-8")
        count = text.count(old_text)
        if count == 0:
            raise ValueError("old_text not found in file")
        updated = text.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        return json.dumps(
            {
                "edited": True,
                "path": target.relative_to(root).as_posix(),
                "occurrences": count,
            },
            ensure_ascii=False,
        )

    @mcp.tool(
        name="workspace_run_shell",
        description="Run a shell command with cwd set to the workspace root.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    def workspace_run_shell(command: str, timeout_seconds: int = 30) -> str:
        if not command.strip():
            raise ValueError("command must be non-empty")
        timeout = max(1, min(_MAX_SHELL_TIMEOUT, timeout_seconds))
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        if offline:
            env.update(_OFFLINE_PACKAGE_MANAGER_ENV)
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            return json.dumps(
                {
                    "timed_out": True,
                    "exit_code": 124,
                    "stdout": _cap_text(str(exc.stdout or ""), _MAX_SHELL_OUTPUT_CHARS),
                    "stderr": _cap_text(str(exc.stderr or ""), _MAX_SHELL_OUTPUT_CHARS),
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "timed_out": False,
                "exit_code": proc.returncode,
                "stdout": _cap_text(proc.stdout, _MAX_SHELL_OUTPUT_CHARS),
                "stderr": _cap_text(proc.stderr, _MAX_SHELL_OUTPUT_CHARS),
            },
            ensure_ascii=False,
        )

    return mcp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serafima workspace stdio MCP server")
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args(argv)
    server = create_server(args.workspace, offline=not args.online)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
