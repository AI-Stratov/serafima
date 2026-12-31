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
