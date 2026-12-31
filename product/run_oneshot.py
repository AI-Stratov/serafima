#!/usr/bin/env python3
"""One-shot headless benchmark CLI compatible with Harness-Bench and CountingProxy."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Literal, cast

PRODUCT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PRODUCT_ROOT.parent
HOST_BACKEND = REPO_ROOT / "platform" / "host" / "src" / "backend"
for _entry in (str(PRODUCT_ROOT), str(HOST_BACKEND)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from serafima_plugin_api import ConfigError, JsonObject  # noqa: E402
from serafima_plugin_sdk.citations import verify_groundedness  # noqa: E402
from serafima_plugin_sdk.intent_ledger import (  # noqa: E402
    extract_trusted_intent_ledger,
)

from composition._types import Provider  # noqa: E402
from composition.benchmark_oneshot import (  # noqa: E402
    BENCHMARK_SYSTEM_PROMPT,
    DEFAULT_BENCHMARK_AGENT_LIMITS,
    build_benchmark_profile,
)
from infrastructure.runtime.profile import build_profile  # noqa: E402
from infrastructure.container.runtime import Runtime  # noqa: E402
from infrastructure.runtime.observability import (  # noqa: E402
    export_benchmark_traces,
    summarize_metrics,
)
from infrastructure.runtime.trace import TraceStore  # noqa: E402

_TIMEOUT_ERROR_CODES = frozenset(
    {"model_deadline", "model_timeout", "agent_model_limit", "agent_tool_limit"}
)
_WORKSPACE_ARTIFACT_NAMES = (".serafima",)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _first_env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _resolve_prompt(args: argparse.Namespace) -> str:
    if args.prompt is not None:
        return str(args.prompt)
    if args.prompt_file is not None:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    env_prompt = os.environ.get("HARNESSBENCH_PROMPT")
    if env_prompt is not None and env_prompt.strip():
        return env_prompt
    if not sys.stdin.isatty():
        data = sys.stdin.read()
        if data.strip():
            return data
    raise ConfigError(
        "Не передана задача: укажите --prompt, --prompt-file, HARNESSBENCH_PROMPT или stdin"
    )


def _read_json_arg_or_file(raw: str) -> str:
    if raw.lstrip().startswith(("{", "[")):
        return raw
    candidate = Path(raw)
    try:
        is_file = candidate.is_file()
    except OSError:
        is_file = False
    return candidate.read_text(encoding="utf-8") if is_file else raw


def _resolve_mcp_servers(
    args: argparse.Namespace, workspace: Path | None
) -> list[JsonObject]:
    servers: list[JsonObject] = []
    explicit_cfg = args.mcp_config
    if explicit_cfg:
        text = _read_json_arg_or_file(explicit_cfg)
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise ConfigError("Некорректный JSON в mcp-config") from exc
        if isinstance(parsed, dict) and "mcp_servers" in parsed:
            parsed = parsed["mcp_servers"]
        if not isinstance(parsed, list) or not all(
            isinstance(item, dict) for item in parsed
        ):
            raise ConfigError("mcp-config должен быть JSON-массивом объектов")
        servers.extend(parsed)
    else:
        for env_name in ("HARNESSBENCH_CONFIG", "SERAFIMA_MCP_SERVERS_JSON"):
            raw_cfg = os.environ.get(env_name, "").strip()
            if not raw_cfg:
                continue
            text = _read_json_arg_or_file(raw_cfg)
            try:
                parsed = json.loads(text)
            except ValueError as exc:
                raise ConfigError("Некорректный JSON в mcp-config") from exc
            if isinstance(parsed, dict):
                if "mcp_servers" not in parsed:
                    continue
                parsed = parsed["mcp_servers"]
            if not isinstance(parsed, list) or not all(
                isinstance(item, dict) for item in parsed
            ):
                raise ConfigError("mcp-config должен быть JSON-массивом объектов")
            servers.extend(parsed)
            break
    if args.workspace_mcp:
        if workspace is None:
            raise ConfigError(
                "--workspace-mcp требует --workspace или HARNESSBENCH_WORKSPACE"
            )
        existing_aliases = {str(row.get("alias") or "") for row in servers}
        if "workspace" not in existing_aliases:
            servers.append(
                {
                    "alias": "workspace",
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [
                        str(PRODUCT_ROOT / "benchmark" / "workspace_mcp.py"),
                        "--workspace",
                        str(workspace),
                    ],
                    "timeout_seconds": 60.0,
                }
            )
    return servers


def _build_trajectory_steps(
    appended_messages: list[JsonObject],
) -> list[dict[str, object]]:
    steps: list[dict[str, object]] = []
    for idx, msg in enumerate(appended_messages):
        role = msg.get("role")
        entry: dict[str, object] = {
            "step": idx,
            "role": role,
            "content": msg.get("content"),
        }
        if role == "assistant":
            calls = msg.get("tool_calls") or []
            entry["tool_calls"] = calls
            entry["reasoning_seen"] = bool(msg.get("reasoning_content"))
        elif role == "tool":
            entry["tool_call_id"] = msg.get("tool_call_id")
            raw_content = msg.get("content")
            if isinstance(raw_content, str):
                try:
                    parsed = json.loads(raw_content)
                    if isinstance(parsed, dict):
                        entry["tool_status"] = parsed.get("status")
                        entry["error_code"] = parsed.get("code")
                        entry["execution_state"] = parsed.get("execution_state")
                except ValueError:
                    pass
        steps.append(entry)
    return steps


def _cleanup_workspace_artifacts(workspace: Path | None) -> bool:
    if workspace is None or not workspace.is_dir():
        return True
    for name in _WORKSPACE_ARTIFACT_NAMES:
        target = workspace / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.exists():
            target.unlink(missing_ok=True)
    for pattern in ("serafima-*.sqlite3", "serafima-*.sqlite3-*"):
        for match in workspace.glob(pattern):
            match.unlink(missing_ok=True)
    leftovers = [
        name for name in _WORKSPACE_ARTIFACT_NAMES if (workspace / name).exists()
    ]
    return not leftovers


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run one Serafima benchmark task headlessly"
    )
    parser.add_argument("--prompt", default=None)
    parser.add_argument("--prompt-file", type=Path, default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--api-key-env", default=None)
    parser.add_argument("--ca-file", default=None)
    parser.add_argument("--workspace", type=Path, default=None)
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument("--trace-dir", type=Path, default=None)
    parser.add_argument("--mcp-config", default=None)
    parser.add_argument("--workspace-mcp", action="store_true")
    parser.add_argument("--engine", choices=("langgraph", "basic"), default="langgraph")
    parser.add_argument("--with-memory", action="store_true")
    parser.add_argument(
        "--max-model-calls",
        type=int,
        default=DEFAULT_BENCHMARK_AGENT_LIMITS["max_model_calls"],
    )
    parser.add_argument(
        "--max-tool-calls",
        type=int,
        default=DEFAULT_BENCHMARK_AGENT_LIMITS["max_tool_calls"],
    )
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=DEFAULT_BENCHMARK_AGENT_LIMITS["max_output_tokens"],
    )
    parser.add_argument("--request-deadline", default="900.0")
    parser.add_argument("--no-request-deadline", action="store_true")
    parser.add_argument("--read-idle-timeout", type=float, default=None)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--no-stream", action="store_true")
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument(
        "--gate-mode",
        choices=("autonomous_gated", "taint_only", "off"),
        default="autonomous_gated",
    )
    parser.add_argument("--no-a1-reasoning-echo", action="store_true")
    parser.add_argument(
        "--reasoning-wire-field",
        choices=("reasoning_content", "reasoning"),
        default="reasoning_content",
    )
    parser.add_argument("--no-a2-idempotency-guard", action="store_true")
    parser.add_argument("--no-a3-microcompact", action="store_true")
    parser.add_argument("--no-a5-conflict-pairs", action="store_true")
    parser.add_argument("--no-a6-verify-citations", action="store_true")
    parser.add_argument("--system-prompt", default=None)
    return parser


def _parse_optional_deadline(raw: str) -> float | None:
    stripped = raw.strip().lower()
    if stripped in ("none", "null", "off", "0"):
        return None
    try:
        value = float(stripped)
    except ValueError as exc:
        raise ConfigError(
            "request-deadline должен быть положительным числом или none"
        ) from exc
    if not math.isfinite(value) or value <= 0.0:
        raise ConfigError("request-deadline должен быть положительным числом или none")
    return value


def _build_model_config(
    args: argparse.Namespace,
    *,
    endpoint: str,
    model_alias: str,
    cred_env: str | None,
    ca_file: str | None,
) -> JsonObject:
    stream = not bool(args.no_stream)
    request_deadline = (
        None
        if args.no_request_deadline
        else _parse_optional_deadline(str(args.request_deadline))
    )
    if args.read_idle_timeout is not None:
        read_idle_timeout = float(args.read_idle_timeout)
    else:
        env_idle = os.environ.get(
            "SERAFIMA_MODEL_READ_IDLE_TIMEOUT_SECONDS", ""
        ).strip()
        if env_idle:
            try:
                read_idle_timeout = float(env_idle)
            except ValueError as exc:
                raise ConfigError(
                    "SERAFIMA_MODEL_READ_IDLE_TIMEOUT_SECONDS должен быть числом"
                ) from exc
        else:
            read_idle_timeout = (
                max(
                    180.0,
                    request_deadline if request_deadline is not None else 900.0,
                )
                if not stream
                else 180.0
            )
    return {
        "endpoint_url": endpoint,
        "model_alias": model_alias,
        "credential_env": cred_env,
        "ca_file": ca_file,
        "connect_timeout_seconds": 15.0,
        "read_idle_timeout_seconds": read_idle_timeout,
        "request_deadline_seconds": request_deadline,
        "max_concurrent_requests": 2,
        "max_request_bytes": 4194304,
        "max_response_bytes": 8388608,
        "reasoning_echo": not args.no_a1_reasoning_echo,
        "reasoning_wire_field": args.reasoning_wire_field,
        "include_stream_usage": stream,
        "stream": stream,
        "max_retries": int(args.max_retries),
        "temperature": args.temperature,
    }


async def _run_async(args: argparse.Namespace) -> int:
    prompt = _resolve_prompt(args)
    endpoint = (
        args.base_url
        or _first_env(
            "SERAFIMA_MODEL_ENDPOINT_URL",
            "SERAFIMA_MODEL_BASE_URL",
            "BENCH_BASE_URL",
            "OPENAI_BASE_URL",
        )
    ).strip()
    if not endpoint:
        raise ConfigError(
            "Не задан URL модели: укажите --base-url или SERAFIMA_MODEL_ENDPOINT_URL"
        )
    model_alias = (
        args.model
        or _first_env(
            "SERAFIMA_MODEL_NAME", "SERAFIMA_MODEL_ALIAS", "BENCH_MODEL", "OPENAI_MODEL"
        )
        or "local-model"
    ).strip()
    cred_env: str | None = args.api_key_env
    if cred_env is None:
        cred_env = next(
            (
                name
                for name in (
                    "SERAFIMA_MODEL_API_KEY",
                    "BENCH_API_KEY",
                    "OPENAI_API_KEY",
                )
                if os.environ.get(name, "").strip()
            ),
            None,
        )
    ca_file_raw = args.ca_file or _first_env("SERAFIMA_MODEL_CA_FILE", "BENCH_CA_FILE")
    ca_file = str(Path(ca_file_raw).resolve()) if ca_file_raw else None

    ws_raw = args.workspace or (
        Path(os.environ["HARNESSBENCH_WORKSPACE"])
        if os.environ.get("HARNESSBENCH_WORKSPACE", "").strip()
        else None
    )
    workspace = ws_raw.resolve() if ws_raw is not None else None
    if workspace is not None and not workspace.is_dir():
        raise ConfigError(f"Каталог workspace не существует: {workspace}")

    temp_state_dir: Path | None = None
    state_raw = args.state_dir or (
        Path(os.environ["HARNESSBENCH_STATE"])
        if os.environ.get("HARNESSBENCH_STATE", "").strip()
        else None
    )
    if state_raw is not None:
        state_dir = state_raw.resolve()
        state_dir.mkdir(parents=True, exist_ok=True)
    else:
        temp_state_dir = Path(
            tempfile.mkdtemp(prefix="serafima-bench-state-")
        ).resolve()
        state_dir = temp_state_dir

    trace_raw = args.trace_dir or (
        Path(os.environ["HARNESSBENCH_TRACE"])
        if os.environ.get("HARNESSBENCH_TRACE", "").strip()
        else None
    )
    trace_dir = trace_raw.resolve() if trace_raw is not None else state_dir / "trace"
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_db_path = trace_dir / "host.sqlite3"
    offload_dir = state_dir / "tool-outputs"

    prev_pythonpath = os.environ.get("PYTHONPATH")
    prev_trace_payloads = os.environ.get("SERAFIMA_HOST_TRACE_PAYLOADS")
    py_path_val = prev_pythonpath or ""
    if str(PRODUCT_ROOT) not in py_path_val.split(os.pathsep):
        os.environ["PYTHONPATH"] = (
            f"{PRODUCT_ROOT}{os.pathsep}{py_path_val}"
            if py_path_val
            else str(PRODUCT_ROOT)
        )
    os.environ["SERAFIMA_HOST_TRACE_PAYLOADS"] = "1"

    mcp_servers = _resolve_mcp_servers(args, workspace)
    router_gate_mode: Literal["intent_ledger", "taint_only", "off"] = (
        "intent_ledger" if args.gate_mode == "autonomous_gated" else args.gate_mode
    )

    model_provider = Provider(
        "serafima-model-openai-compat",
        "serafima_model_openai_compat.plugin:create",
        _build_model_config(
            args,
            endpoint=endpoint,
            model_alias=model_alias,
            cred_env=cred_env,
            ca_file=ca_file,
        ),
    )
    raw_profile = build_benchmark_profile(
        model=model_provider,
        mcp_servers=mcp_servers,
        agent_engine=args.engine,
        agent_limits={
            "max_model_calls": int(args.max_model_calls),
            "max_tool_calls": int(args.max_tool_calls),
            "max_output_tokens": int(args.max_output_tokens),
        },
        include_memory=bool(args.with_memory),
        memory_engine_config={"preserve_conflict_pairs": not args.no_a5_conflict_pairs},
        gate_mode=router_gate_mode,
        idempotency_guard=not args.no_a2_idempotency_guard,
        microcompact=not args.no_a3_microcompact,
        offload_dir=str(offload_dir),
    )
    profile = build_profile(raw_profile)
    runtime = Runtime(
        profile=profile,
        data_dir=state_dir,
        trace_db_path=trace_db_path,
    )
    run_id = f"bench-{uuid.uuid4().hex[:12]}"
    ledger = extract_trusted_intent_ledger(
        prompt,
        workspace_root=str(workspace) if workspace is not None else None,
        allow_workspace_writes=bool(args.workspace_mcp),
    )
    invocation_context: JsonObject = {
        "kind": "benchmark_oneshot",
        "run_id": run_id,
        "track_taint": True,
        "trusted_intent": ledger.to_json(),
    }
    system_prompt = args.system_prompt or BENCHMARK_SYSTEM_PROMPT
    exit_code = 1
    result_payload: dict[str, object] = {"run_id": run_id, "status": "failed"}
    trajectory_steps: list[dict[str, object]] = []

    try:
        await runtime.start()
        try:
            _, _, output, err = await runtime.invoke_root(
                "agent",
                "agent.execute.v1",
                {
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    "invocation_context": invocation_context,
                },
            )
        finally:
            await runtime.stop()

        if err is not None:
            err_code = str(err.get("code") or "runtime_error")
            exit_code = 124 if err_code in _TIMEOUT_ERROR_CODES else 1
            result_payload = {
                "run_id": run_id,
                "status": "timeout" if exit_code == 124 else "error",
                "error": err,
            }
        else:
            out_dict = cast(JsonObject, output)
            text = str(out_dict.get("text") or "")
            appended = cast("list[JsonObject]", out_dict.get("appended_messages") or [])
            if not args.no_a6_verify_citations:
                allowed = [prompt] + [
                    str(item.get("content") or "")
                    for item in appended
                    if isinstance(item, dict) and item.get("role") == "tool"
                ]
                report = verify_groundedness(text, allowed, strip_ungrounded_urls=True)
                if not report.passed and report.sanitized_text != text:
                    text = report.sanitized_text
            trajectory_steps = _build_trajectory_steps(appended)
            exit_code = 0
            result_payload = {
                "run_id": run_id,
                "status": "completed",
                "text": text,
                "model_calls": out_dict.get("model_calls"),
                "tool_calls": out_dict.get("tool_calls"),
            }
    finally:
        workspace_clean = _cleanup_workspace_artifacts(workspace)
        result_payload["workspace_clean"] = workspace_clean
        result_payload["exit_code"] = exit_code
        if trace_db_path.is_file():
            inspect_store = TraceStore.open_inspect(trace_db_path)
            try:
                counts = export_benchmark_traces(
                    inspect_store,
                    trace_dir,
                    trajectory_steps=trajectory_steps or None,
                )
                result_payload["metrics"] = summarize_metrics(inspect_store)
                result_payload["trace_artifacts"] = counts
            finally:
                inspect_store.close()
        (trace_dir / "result.json").write_text(
            json.dumps(result_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if temp_state_dir is not None and not trace_dir.is_relative_to(temp_state_dir):
            shutil.rmtree(temp_state_dir, ignore_errors=True)
        if prev_pythonpath is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = prev_pythonpath
        if prev_trace_payloads is None:
            os.environ.pop("SERAFIMA_HOST_TRACE_PAYLOADS", None)
        else:
            os.environ["SERAFIMA_HOST_TRACE_PAYLOADS"] = prev_trace_payloads

    print(json.dumps(result_payload, ensure_ascii=False))
    return exit_code


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run_async(args))
    except ConfigError as exc:
        print(
            json.dumps(
                {"status": "config_error", "error": str(exc)}, ensure_ascii=False
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
