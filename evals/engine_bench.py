"""Benchmark comparing agent-basic and agent-langgraph engines behind agent.execute.v1."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from evals._common import percentile, run_json_cli

from serafima_agent_basic.plugin import create_available as create_basic
from serafima_agent_langgraph.plugin import create as create_langgraph
from serafima_model_openai_compat.plugin import create as create_model
from serafima_plugin_api import CallContext, JsonObject, PackageIdentity, ServiceError
from serafima_plugin_sdk import PluginHarness

LIMITS: JsonObject = {
    "max_model_calls": 4,
    "max_tool_calls": 4,
    "max_output_tokens": 256,
}

BASIC_ART = PackageIdentity(
    "serafima-agent-basic", "0.1.0", "serafima_agent_basic", "editable", "a" * 64, None
)
LG_ART = PackageIdentity(
    "serafima-agent-langgraph",
    "0.1.0",
    "serafima_agent_langgraph",
    "editable",
    "b" * 64,
    None,
)
MODEL_ART = PackageIdentity(
    "serafima-model-openai-compat",
    "0.1.0",
    "serafima_model_openai_compat",
    "editable",
    "c" * 64,
    None,
)


def _measure_isolated_import(module_path: str) -> dict[str, float]:
    probe = (
        "import json, sys, time\n"
        "t0 = time.perf_counter()\n"
        f"__import__({module_path!r})\n"
        "elapsed_ms = (time.perf_counter() - t0) * 1000.0\n"
        "try:\n"
        "    import resource\n"
        "    usage = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)\n"
        "    rss_mb = usage / (1024 * 1024) if sys.platform == 'darwin' else usage / 1024\n"
        "except ImportError:\n"
        "    rss_mb = 0.0\n"
        "print(json.dumps({'cold_start_ms': round(elapsed_ms, 2), 'rss_mb': round(rss_mb, 2)}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    return {
        "cold_start_ms": float(parsed["cold_start_ms"]),
        "rss_mb": float(parsed["rss_mb"]),
    }


def _live_model_config() -> JsonObject:
    endpoint = os.environ.get("SERAFIMA_MODEL_BASE_URL") or os.environ.get(
        "SERAFIMA_MODEL_ENDPOINT_URL"
    )
    if not endpoint:
        raise RuntimeError(
            "Для --live-llm задайте SERAFIMA_MODEL_BASE_URL или SERAFIMA_MODEL_ENDPOINT_URL"
        )
    model_name = os.environ.get("SERAFIMA_MODEL_NAME", "gpt-4o-mini")
    credential_env = (
        "SERAFIMA_MODEL_API_KEY" if os.environ.get("SERAFIMA_MODEL_API_KEY") else None
    )
    return {
        "endpoint_url": endpoint,
        "model_alias": model_name,
        "credential_env": credential_env,
        "ca_file": None,
        "connect_timeout_seconds": 10.0,
        "read_idle_timeout_seconds": 30.0,
        "request_deadline_seconds": 60.0,
        "max_concurrent_requests": 2,
        "max_request_bytes": 262_144,
        "max_response_bytes": 262_144,
    }


def _make_tools_list(available: bool = True):
    async def stub(
        ref: Any, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _ = ref, payload, context
        return {
            "tools": (
                [
                    {
                        "name": "repo_lookup",
                        "description": "Lookup repo summary",
                        "input_schema": {"type": "object"},
                    }
                ]
                if available
                else []
            ),
            "providers": [
                {
                    "provider_instance_id": "tools_router",
                    "tool_names": ["repo_lookup"],
                    "status": "available" if available else "unavailable",
                    "reason": (
                        None
                        if available
                        else {"code": "instance_unavailable", "area_id": "core"}
                    ),
                }
            ],
        }

    return stub


def _live_tool_loop_passed(out: JsonObject, invoked_count: int) -> bool:
    text = out.get("text")
    tool_calls = out.get("tool_calls")
    model_calls = out.get("model_calls")
    return (
        isinstance(text, str)
        and bool(text.strip())
        and isinstance(tool_calls, int)
        and not isinstance(tool_calls, bool)
        and tool_calls >= 1
        and isinstance(model_calls, int)
        and not isinstance(model_calls, bool)
        and model_calls >= 2
        and invoked_count >= 1
    )


async def _run_engine_scenarios(
    factory: Any,
    artifact: PackageIdentity,
    base_dir: Path,
    *,
    is_langgraph: bool,
    live_model_harness: PluginHarness | None = None,
) -> dict[str, Any]:
    latencies: list[float] = []
    steps: list[int] = []
    passed = 0
    total = 2 if live_model_harness is not None else 5
    mermaid_graph = ""
    checkpoint_resume_ok = False
    module_name = (
        "serafima_agent_langgraph.plugin"
        if is_langgraph
        else "serafima_agent_basic.plugin"
    )
    isolated = _measure_isolated_import(module_name)

    loop_tool_invocations: list[JsonObject] = []

    async def tool_call_stub(
        ref: Any, payload: JsonObject, ctx: CallContext | None
    ) -> JsonObject:
        _ = ref, ctx
        loop_tool_invocations.append(dict(payload))
        return {"status": "ok", "content": '{"repo":"demo","status":"green"}'}

    async def live_model_stub(
        ref: Any, payload: JsonObject, ctx: CallContext | None
    ) -> JsonObject:
        _ = ref
        assert live_model_harness is not None
        return await live_model_harness.invoke("model.complete.v0", payload, ctx)

    direct_model = (
        live_model_stub if live_model_harness is not None else _scenario_model("direct")
    )
    async with PluginHarness(
        factory,
        LIMITS,
        "agent",
        base_dir / "main",
        artifact,
        stubs={
            "model": direct_model,
            "tools_list": _make_tools_list(True),
            "tools_call": tool_call_stub,
        },
    ) as h:
        t0 = time.perf_counter()
        out = await h.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент Серафима."},
                    {"role": "user", "content": "Ответь коротко: статус?"},
                ],
                "invocation_context": None,
            },
            CallContext("e-direct", "c1", None),
        )
        latencies.append((time.perf_counter() - t0) * 1000.0)
        steps.append(int(out["model_calls"]) + int(out["tool_calls"]))
        if live_model_harness is not None:
            if isinstance(out.get("text"), str) and out["text"].strip():
                passed += 1
        elif out["text"] == "Готово." and out["model_calls"] == 1:
            passed += 1
        if is_langgraph:
            topo = await h.invoke("agent.graph.mermaid.v1", {})
            mermaid_graph = str(topo["mermaid"])

    loop_tool_invocations.clear()
    loop_model = (
        live_model_stub
        if live_model_harness is not None
        else _scenario_model("tool_loop")
    )
    async with PluginHarness(
        factory,
        LIMITS,
        "agent",
        base_dir / "loop",
        artifact,
        stubs={
            "model": loop_model,
            "tools_list": _make_tools_list(True),
            "tools_call": tool_call_stub,
        },
    ) as h:
        t0 = time.perf_counter()
        out = await h.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент Серафима."},
                    {
                        "role": "user",
                        "content": "Вызови repo_lookup и кратко сообщи статус demo.",
                    },
                ],
                "invocation_context": None,
            },
            CallContext("e-loop", "c2", None),
        )
        latencies.append((time.perf_counter() - t0) * 1000.0)
        steps.append(int(out["model_calls"]) + int(out["tool_calls"]))
        if live_model_harness is not None:
            if _live_tool_loop_passed(out, len(loop_tool_invocations)):
                passed += 1
        elif out["model_calls"] == 2 and out["tool_calls"] == 1:
            passed += 1

    if live_model_harness is None:
        seen_system: list[str] = []
        seen_user: list[str] = []

        async def notice_model(
            ref: Any, payload: JsonObject, ctx: CallContext | None
        ) -> JsonObject:
            _ = ref, ctx
            seen_system.append(str(payload["messages"][0]["content"]))
            seen_user.append(str(payload["messages"][-1]["content"]))
            return {
                "message": {
                    "role": "assistant",
                    "content": "Инструмент недоступен.",
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }

        async with PluginHarness(
            factory,
            LIMITS,
            "agent",
            base_dir / "unavail",
            artifact,
            stubs={
                "model": notice_model,
                "tools_list": _make_tools_list(False),
                "tools_call": tool_call_stub,
            },
        ) as h:
            t0 = time.perf_counter()
            out = await h.invoke(
                "agent.execute.v1",
                {
                    "messages": [
                        {"role": "system", "content": "Ты ассистент Серафима."},
                        {"role": "user", "content": "Проверь demo"},
                    ],
                    "invocation_context": None,
                },
                CallContext("e-unavail", "c3", None),
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)
            steps.append(int(out["model_calls"]) + int(out["tool_calls"]))
            if (
                seen_system
                and seen_system[0] == "Ты ассистент Серафима."
                and seen_user
                and "недоступны" in seen_user[0]
            ):
                passed += 1

        async with PluginHarness(
            factory,
            {"max_model_calls": 2, "max_tool_calls": 5, "max_output_tokens": 128},
            "agent",
            base_dir / "mlim",
            artifact,
            stubs={
                "model": _scenario_model("infinite"),
                "tools_list": _make_tools_list(True),
                "tools_call": tool_call_stub,
            },
        ) as h:
            t0 = time.perf_counter()
            try:
                await h.invoke(
                    "agent.execute.v1",
                    {
                        "messages": [
                            {"role": "system", "content": "Ты ассистент Серафима."},
                            {"role": "user", "content": "loop"},
                        ],
                        "invocation_context": None,
                    },
                    CallContext("e-mlim", "c4", None),
                )
            except ServiceError as exc:
                if exc.code == "agent_model_limit":
                    passed += 1
            latencies.append((time.perf_counter() - t0) * 1000.0)

        async with PluginHarness(
            factory,
            {"max_model_calls": 3, "max_tool_calls": 1, "max_output_tokens": 128},
            "agent",
            base_dir / "tlim",
            artifact,
            stubs={
                "model": _scenario_model("batch2"),
                "tools_list": _make_tools_list(True),
                "tools_call": tool_call_stub,
            },
        ) as h:
            t0 = time.perf_counter()
            try:
                await h.invoke(
                    "agent.execute.v1",
                    {
                        "messages": [
                            {"role": "system", "content": "Ты ассистент Серафима."},
                            {"role": "user", "content": "batch"},
                        ],
                        "invocation_context": None,
                    },
                    CallContext("e-tlim", "c5", None),
                )
            except ServiceError as exc:
                if exc.code == "agent_tool_limit":
                    passed += 1
            latencies.append((time.perf_counter() - t0) * 1000.0)

    if is_langgraph:
        hitl_dir = base_dir / "hitl"
        stubs_hitl = {
            "model": _scenario_model("tool_loop"),
            "tools_list": _make_tools_list(True),
            "tools_call": tool_call_stub,
        }
        async with PluginHarness(
            factory, LIMITS, "agent", hitl_dir, artifact, stubs=stubs_hitl
        ) as h:
            paused = await h.invoke(
                "agent.checkpoint.run.v1",
                {
                    "thread_id": "bench-hitl-1",
                    "messages": [
                        {"role": "system", "content": "Ты ассистент Серафима."},
                        {"role": "user", "content": "Проверь demo"},
                    ],
                    "invocation_context": None,
                    "interrupt_before_tools": ["repo_lookup"],
                },
                CallContext("e-h1", "ch1", None),
            )
        if paused["status"] == "interrupted":
            async with PluginHarness(
                factory, LIMITS, "agent", hitl_dir, artifact, stubs=stubs_hitl
            ) as h:
                resumed = await h.invoke(
                    "agent.checkpoint.resume.v1",
                    {"thread_id": "bench-hitl-1", "decision": {"approved": True}},
                    CallContext("e-h2", "ch2", None),
                )
                checkpoint_resume_ok = resumed["status"] == "completed"

    return {
        "engine": "langgraph" if is_langgraph else "basic",
        "live_llm": live_model_harness is not None,
        "pass_rate": round(passed / total, 4),
        "avg_steps": round(sum(steps) / len(steps), 2) if steps else 0.0,
        "p50_ms": percentile(latencies, 50.0),
        "p95_ms": percentile(latencies, 95.0),
        "cold_start_ms": isolated["cold_start_ms"],
        "rss_mb": isolated["rss_mb"],
        "checkpoint_resume_ok": checkpoint_resume_ok,
        "mermaid": mermaid_graph,
    }


def _scenario_model(kind: str):
    async def stub(
        ref: Any, payload: JsonObject, ctx: CallContext | None
    ) -> JsonObject:
        _ = ref, ctx
        msgs = payload["messages"]
        has_tool = any(m.get("role") == "tool" for m in msgs)
        if kind == "direct":
            return {
                "message": {
                    "role": "assistant",
                    "content": "Готово.",
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }
        if kind == "tool_loop":
            if not has_tool:
                return {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "tc-1", "name": "repo_lookup", "arguments": {}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "Готово.",
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }
        if kind == "batch2":
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "b1", "name": "repo_lookup", "arguments": {}},
                        {"id": "b2", "name": "repo_lookup", "arguments": {}},
                    ],
                },
                "finish_reason": "tool_calls",
            }
        idx = len(msgs)
        return {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": f"inf-{idx}", "name": "repo_lookup", "arguments": {}}
                ],
            },
            "finish_reason": "tool_calls",
        }

    return stub


async def _run_all_async(*, live_llm: bool = False) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="serafima-engine-bench-") as tmp:
        root = Path(tmp)
        if live_llm:
            model_cfg = _live_model_config()
            async with PluginHarness(
                create_model, model_cfg, "model", root / "model", MODEL_ART, stubs={}
            ) as model_h:
                basic = await _run_engine_scenarios(
                    create_basic,
                    BASIC_ART,
                    root / "basic",
                    is_langgraph=False,
                    live_model_harness=model_h,
                )
                langgraph = await _run_engine_scenarios(
                    create_langgraph,
                    LG_ART,
                    root / "langgraph",
                    is_langgraph=True,
                    live_model_harness=model_h,
                )
        else:
            basic = await _run_engine_scenarios(
                create_basic, BASIC_ART, root / "basic", is_langgraph=False
            )
            langgraph = await _run_engine_scenarios(
                create_langgraph, LG_ART, root / "langgraph", is_langgraph=True
            )
    return {"basic": basic, "langgraph": langgraph}


def run_benchmark(*, live_llm: bool = False) -> dict[str, Any]:
    return asyncio.run(_run_all_async(live_llm=live_llm))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Engine benchmark")
    parser.add_argument("--live-llm", action="store_true")
    args = parser.parse_args()
    raise SystemExit(run_json_cli(lambda: run_benchmark(live_llm=args.live_llm)))
