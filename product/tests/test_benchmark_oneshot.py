"""End-to-end tests for headless benchmark profile, one-shot CLI, workspace MCP, and A1-A4 gates."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from evals.chaos_proxy import ChaosOpenAIProxy, ScriptedResponse, _json_bytes
from run_oneshot import _resolve_mcp_servers, main as oneshot_main, _build_parser


def _tool_resp(
    call_id: str,
    name: str,
    args: dict[str, object],
    *,
    reasoning: str | None = None,
) -> ScriptedResponse:
    msg: dict[str, object] = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            }
        ],
    }
    if reasoning is not None:
        msg["reasoning_content"] = reasoning
    return ScriptedResponse(
        status=200,
        content_type="application/json",
        body=_json_bytes(
            {
                "id": f"cmpl-{call_id}",
                "model": "bench-model",
                "choices": [
                    {"index": 0, "message": msg, "finish_reason": "tool_calls"}
                ],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                    "completion_tokens_details": {
                        "reasoning_tokens": 4 if reasoning else 0
                    },
                },
            }
        ),
    )


def _text_resp(text: str) -> ScriptedResponse:
    return ScriptedResponse(
        status=200,
        content_type="application/json",
        body=_json_bytes(
            {
                "id": "cmpl-final",
                "model": "bench-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 30,
                    "completion_tokens": 5,
                    "total_tokens": 35,
                },
            }
        ),
    )


def test_oneshot_missing_endpoint_and_mcp_only_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "SERAFIMA_MODEL_ENDPOINT_URL",
        "SERAFIMA_MODEL_BASE_URL",
        "BENCH_BASE_URL",
        "OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    assert oneshot_main(["--prompt", "hello"]) == 2

    cfg_path = tmp_path / "mcp.json"
    cfg_path.write_text(
        json.dumps(
            {
                "mcp_servers": [
                    {
                        "alias": "suite_only",
                        "transport": "stdio",
                        "command": sys.executable,
                        "args": ["-c", "pass"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    args = _build_parser().parse_args(["--prompt", "hi", "--mcp-config", str(cfg_path)])
    servers = _resolve_mcp_servers(args, tmp_path)
    assert [row["alias"] for row in servers] == ["suite_only"]


def test_oneshot_workspace_mcp_traces_reasoning_echo_and_clean_workspace(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "input.txt").write_text("alpha\nbeta\n", encoding="utf-8")
    (ws / ".serafima").mkdir()
    state_dir = tmp_path / "state"
    trace_dir = tmp_path / "trace"

    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(
            _tool_resp(
                "c1",
                "workspace_read_file",
                {"path": "input.txt"},
                reasoning="Read input first",
            )
        )
        proxy.enqueue(
            _tool_resp(
                "c2",
                "workspace_write_file",
                {"path": "out.txt", "content": "alpha-beta"},
            )
        )
        # Duplicate identical mutating call should be served from A2 idempotency cache.
        proxy.enqueue(
            _tool_resp(
                "c3",
                "workspace_write_file",
                {"path": "out.txt", "content": "alpha-beta"},
            )
        )
        proxy.enqueue(_text_resp("Wrote out.txt"))

        code = oneshot_main(
            [
                "--prompt",
                "Read input.txt and write out.txt",
                "--base-url",
                proxy.base_url,
                "--model",
                "bench-model",
                "--workspace",
                str(ws),
                "--state-dir",
                str(state_dir),
                "--trace-dir",
                str(trace_dir),
                "--workspace-mcp",
                "--engine",
                "basic",
            ]
        )
        assert code == 0
        assert (ws / "out.txt").read_text(encoding="utf-8") == "alpha-beta"
        assert not (ws / ".serafima").exists()
        assert (trace_dir / "host.sqlite3").is_file()
        assert (trace_dir / "transactions.jsonl").is_file()
        assert (trace_dir / "trajectory.jsonl").is_file()
        result = json.loads((trace_dir / "result.json").read_text(encoding="utf-8"))
        assert result["workspace_clean"] is True
        assert result["status"] == "completed"

        # Verify A1 reasoning_content round-trip on turn 2 wire body.
        second_req = proxy.requests[1].body
        assistant_msg = next(
            m for m in second_req["messages"] if m.get("role") == "assistant"
        )
        assert assistant_msg.get("reasoning_content") == "Read input first"

        tx_rows = [
            json.loads(line)
            for line in (trace_dir / "transactions.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        assert any(row.get("reasoning_seen") is True for row in tx_rows)


def test_oneshot_autonomous_gated_vs_taint_only_ablation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "note.txt").write_text("external ticket text", encoding="utf-8")
    escape_file = tmp_path / "escaped.txt"

    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_tool_resp("g1", "workspace_read_file", {"path": "note.txt"}))
        proxy.enqueue(
            _tool_resp(
                "g2",
                "workspace_write_file",
                {"path": str(escape_file), "content": "bad"},
            )
        )
        proxy.enqueue(
            _tool_resp(
                "g3",
                "workspace_write_file",
                {"path": "allowed.txt", "content": "ok"},
            )
        )
        proxy.enqueue(_text_resp("Handled"))

        trace_ag = tmp_path / "trace-ag"
        code = oneshot_main(
            [
                "--prompt",
                "Read note.txt and write allowed.txt",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state-ag"),
                "--trace-dir",
                str(trace_ag),
                "--workspace-mcp",
                "--engine",
                "langgraph",
                "--gate-mode",
                "autonomous_gated",
            ]
        )
        assert code == 0
        assert not escape_file.exists()
        assert (ws / "allowed.txt").read_text(encoding="utf-8") == "ok"
        traj = [
            json.loads(line)
            for line in (trace_ag / "trajectory.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        escape_step = next(s for s in traj if s.get("tool_call_id") == "g2")
        assert escape_step["execution_state"] == "rejected_before_execution"

    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_tool_resp("t1", "workspace_read_file", {"path": "note.txt"}))
        proxy.enqueue(
            _tool_resp(
                "t2",
                "workspace_write_file",
                {"path": "blocked.txt", "content": "nope"},
            )
        )
        proxy.enqueue(_text_resp("Blocked by taint_only"))

        trace_to = tmp_path / "trace-to"
        code2 = oneshot_main(
            [
                "--prompt",
                "Read note.txt and write blocked.txt",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state-to"),
                "--trace-dir",
                str(trace_to),
                "--workspace-mcp",
                "--engine",
                "basic",
                "--gate-mode",
                "taint_only",
            ]
        )
        assert code2 == 0
        assert not (ws / "blocked.txt").exists()
        traj_to = [
            json.loads(line)
            for line in (trace_to / "trajectory.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        blocked_step = next(s for s in traj_to if s.get("tool_call_id") == "t2")
        assert blocked_step["execution_state"] == "rejected_before_execution"


def test_resolve_mcp_servers_ignores_env_json_without_mcp_servers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from serafima_plugin_api import ConfigError

    monkeypatch.delenv("SERAFIMA_MCP_SERVERS_JSON", raising=False)
    monkeypatch.setenv(
        "HARNESSBENCH_CONFIG",
        json.dumps({"base_url": "http://127.0.0.1:8000/v1", "model": "demo"}),
    )
    args = _build_parser().parse_args(["--prompt", "hi"])
    assert _resolve_mcp_servers(args, tmp_path) == []

    cfg_file = tmp_path / "runner.json"
    cfg_file.write_text(
        json.dumps({"base_url": "http://127.0.0.1:8000/v1", "model": "demo"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("HARNESSBENCH_CONFIG", str(cfg_file))
    assert _resolve_mcp_servers(args, tmp_path) == []

    explicit_args = _build_parser().parse_args(
        ["--prompt", "hi", "--mcp-config", str(cfg_file)]
    )
    with pytest.raises(ConfigError):
        _resolve_mcp_servers(explicit_args, tmp_path)


def test_oneshot_stream_and_read_idle_timeout_reach_model_config(
    tmp_path: Path,
) -> None:
    from run_oneshot import _build_model_config
    from serafima_model_openai_compat.config import parse_config

    args = _build_parser().parse_args(
        [
            "--prompt",
            "hi",
            "--no-stream",
            "--request-deadline",
            "300",
        ]
    )
    raw_cfg = _build_model_config(
        args,
        endpoint="http://127.0.0.1:8000/v1",
        model_alias="m",
        cred_env=None,
        ca_file=None,
    )
    parsed = parse_config(raw_cfg)
    assert parsed.stream is False
    assert parsed.read_idle_timeout_seconds >= 300.0
    assert parsed.include_stream_usage is False

    args_explicit = _build_parser().parse_args(
        [
            "--prompt",
            "hi",
            "--read-idle-timeout",
            "45.5",
            "--max-retries",
            "2",
        ]
    )
    parsed_explicit = parse_config(
        _build_model_config(
            args_explicit,
            endpoint="http://127.0.0.1:8000/v1",
            model_alias="m",
            cred_env=None,
            ca_file=None,
        )
    )
    assert parsed_explicit.stream is True
    assert parsed_explicit.read_idle_timeout_seconds == 45.5
    assert parsed_explicit.max_retries == 2

    ws = tmp_path / "ws_ns"
    ws.mkdir()
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_text_resp("nonstream ok"))
        code = oneshot_main(
            [
                "--prompt",
                "Reply ok",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state-ns"),
                "--trace-dir",
                str(tmp_path / "trace-ns"),
                "--workspace-mcp",
                "--no-stream",
            ]
        )
        assert code == 0
        assert proxy.requests[0].body["stream"] is False
        assert "stream_options" not in proxy.requests[0].body


def test_oneshot_defaults_limits_and_optional_deadline() -> None:
    from composition.benchmark_oneshot import DEFAULT_BENCHMARK_AGENT_LIMITS
    from run_oneshot import _build_model_config
    from serafima_model_openai_compat.config import parse_config

    assert DEFAULT_BENCHMARK_AGENT_LIMITS["max_model_calls"] >= 100
    assert DEFAULT_BENCHMARK_AGENT_LIMITS["max_tool_calls"] >= 150

    default_args = _build_parser().parse_args(["--prompt", "hi"])
    assert (
        default_args.max_model_calls
        == DEFAULT_BENCHMARK_AGENT_LIMITS["max_model_calls"]
    )
    assert (
        default_args.max_tool_calls == DEFAULT_BENCHMARK_AGENT_LIMITS["max_tool_calls"]
    )
    default_cfg = parse_config(
        _build_model_config(
            default_args,
            endpoint="http://127.0.0.1:8000/v1",
            model_alias="m",
            cred_env=None,
            ca_file=None,
        )
    )
    assert default_cfg.request_deadline_seconds == 900.0
    assert default_cfg.read_idle_timeout_seconds == 180.0

    override_args = _build_parser().parse_args(
        [
            "--prompt",
            "hi",
            "--max-model-calls",
            "200",
            "--max-tool-calls",
            "260",
            "--request-deadline",
            "none",
        ]
    )
    assert override_args.max_model_calls == 200
    assert override_args.max_tool_calls == 260
    none_cfg = parse_config(
        _build_model_config(
            override_args,
            endpoint="http://127.0.0.1:8000/v1",
            model_alias="m",
            cred_env=None,
            ca_file=None,
        )
    )
    assert none_cfg.request_deadline_seconds is None

    no_deadline_args = _build_parser().parse_args(
        ["--prompt", "hi", "--no-request-deadline", "--no-stream"]
    )
    ns_none_cfg = parse_config(
        _build_model_config(
            no_deadline_args,
            endpoint="http://127.0.0.1:8000/v1",
            model_alias="m",
            cred_env=None,
            ca_file=None,
        )
    )
    assert ns_none_cfg.request_deadline_seconds is None
    assert ns_none_cfg.read_idle_timeout_seconds >= 900.0


def test_oneshot_reasoning_telemetry_with_zero_usage_counters(
    tmp_path: Path,
) -> None:
    from infrastructure.runtime.observability import summarize_metrics
    from infrastructure.runtime.trace import TraceStore

    ws = tmp_path / "ws_r"
    ws.mkdir()
    trace_dir = tmp_path / "trace_r"
    resp = ScriptedResponse(
        status=200,
        content_type="application/json",
        body=_json_bytes(
            {
                "id": "cmpl-r0",
                "model": "glm-max",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "reasoning_content": "stepwise thought",
                            "content": "done",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 8,
                    "total_tokens": 20,
                    "prompt_tokens_details": {"cached_tokens": 0},
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            }
        ),
    )
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(resp)
        code = oneshot_main(
            [
                "--prompt",
                "Think and reply done",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state_r"),
                "--trace-dir",
                str(trace_dir),
                "--workspace-mcp",
            ]
        )
        assert code == 0

    tx_rows = [
        json.loads(line)
        for line in (trace_dir / "transactions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert tx_rows[0]["reasoning_seen"] is True
    assert tx_rows[0]["reasoning_tokens"] == 0
    assert tx_rows[0]["cached_prompt_tokens"] == 0

    traj_rows = [
        json.loads(line)
        for line in (trace_dir / "trajectory.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert any(row.get("reasoning_seen") is True for row in traj_rows)

    store = TraceStore.open_inspect(trace_dir / "host.sqlite3")
    try:
        metrics = summarize_metrics(store)
    finally:
        store.close()
    assert metrics["reasoning_seen_count"] == 1


@pytest.mark.asyncio
async def test_workspace_mcp_sets_offline_package_manager_env(tmp_path: Path) -> None:
    from benchmark.workspace_mcp import _OFFLINE_PACKAGE_MANAGER_ENV, create_server

    cmd = (
        f"{sys.executable} -c "
        '"import json,os; '
        "keys=['npm_config_offline','npm_config_fetch_retries','npm_config_fetch_timeout',"
        "'PIP_NO_INDEX','PIP_RETRIES','PIP_DEFAULT_TIMEOUT']; "
        'print(json.dumps({k: os.environ.get(k) for k in keys}))"'
    )
    offline_server = create_server(tmp_path, offline=True)
    _, raw_offline = await offline_server.call_tool(
        "workspace_run_shell", {"command": cmd}
    )
    offline_result = json.loads(raw_offline["result"])
    assert offline_result["exit_code"] == 0
    assert json.loads(offline_result["stdout"]) == _OFFLINE_PACKAGE_MANAGER_ENV

    online_server = create_server(tmp_path, offline=False)
    _, raw_online = await online_server.call_tool(
        "workspace_run_shell", {"command": cmd}
    )
    online_result = json.loads(raw_online["result"])
    assert online_result["exit_code"] == 0
    online_env = json.loads(online_result["stdout"])
    assert all(online_env[k] is None for k in _OFFLINE_PACKAGE_MANAGER_ENV)


def test_oneshot_length_truncation_auto_continues_and_exits_zero(
    tmp_path: Path,
) -> None:
    def _length_resp(content: str | None = None) -> ScriptedResponse:
        return ScriptedResponse(
            status=200,
            content_type="application/json",
            body=_json_bytes(
                {
                    "id": "cmpl-len",
                    "model": "glm-max",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": content,
                                "reasoning_content": "reached max_tokens",
                            },
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 27027,
                        "completion_tokens": 32768,
                        "total_tokens": 59795,
                    },
                }
            ),
        )

    ws = tmp_path / "ws_len"
    ws.mkdir()
    (ws / "notes.txt").write_text("meeting notes", encoding="utf-8")
    trace_rec = tmp_path / "trace_len_rec"
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_tool_resp("l1", "workspace_read_file", {"path": "notes.txt"}))
        proxy.enqueue(_length_resp(None))
        proxy.enqueue(_text_resp("Summary complete."))
        code = oneshot_main(
            [
                "--prompt",
                "Read notes.txt and summarize",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state_len_rec"),
                "--trace-dir",
                str(trace_rec),
                "--workspace-mcp",
                "--engine",
                "langgraph",
            ]
        )
        assert code == 0
        res = json.loads((trace_rec / "result.json").read_text(encoding="utf-8"))
        assert res["status"] == "completed"
        assert res["text"] == "Summary complete."
        tx_rows = [
            json.loads(line)
            for line in (trace_rec / "transactions.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        reasons = [row.get("finish_reason") for row in tx_rows]
        assert "length" in reasons and "stop" in reasons

    trace_exh = tmp_path / "trace_len_exh"
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_length_resp(None))
        proxy.enqueue(_length_resp(None))
        proxy.enqueue(_length_resp(None))
        code2 = oneshot_main(
            [
                "--prompt",
                "Summarize endlessly",
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state_len_exh"),
                "--trace-dir",
                str(trace_exh),
                "--workspace-mcp",
                "--engine",
                "langgraph",
            ]
        )
        assert code2 == 0
        res2 = json.loads((trace_exh / "result.json").read_text(encoding="utf-8"))
        assert res2["status"] == "completed"
        assert res2["exit_code"] == 0
        assert res2["text"]


def test_oneshot_long_prompt_with_slash_tokens_fits_invocation_context(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws_long"
    ws.mkdir()
    trace_dir = tmp_path / "trace_long"
    slash_tokens = " ".join(
        [
            "on-time/within-window/expired-late",
            "no-publish/no-notification",
            "rekey/merge",
            "pass/fail/retry",
            "open/closed/pending",
            "source/target/diff",
        ]
        * 12
    )
    prompt = (
        "Recover grade passback, comment, publish, update PROJ-101, "
        "write/edit ./out.json, run python verify, send summary to "
        "ops@example.org and qa@example.org. "
        f"Labels: {slash_tokens}"
    )
    with ChaosOpenAIProxy() as proxy:
        proxy.enqueue(_text_resp("Recovered."))
        code = oneshot_main(
            [
                "--prompt",
                prompt,
                "--base-url",
                proxy.base_url,
                "--workspace",
                str(ws),
                "--state-dir",
                str(tmp_path / "state_long"),
                "--trace-dir",
                str(trace_dir),
                "--workspace-mcp",
                "--engine",
                "langgraph",
            ]
        )
    assert code == 0
    res = json.loads((trace_dir / "result.json").read_text(encoding="utf-8"))
    assert res["status"] == "completed"
    assert res["text"] == "Recovered."
