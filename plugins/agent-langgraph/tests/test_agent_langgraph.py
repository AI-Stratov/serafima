from __future__ import annotations

from pathlib import Path

import pytest
from serafima_plugin_api import CallContext, PackageIdentity, ServiceError
from serafima_plugin_sdk import PluginHarness

from serafima_agent_langgraph.plugin import create

ARTIFACT = PackageIdentity(
    "serafima-agent-langgraph",
    "0.1.0",
    "serafima_agent_langgraph",
    "editable",
    "a" * 64,
    None,
)

LIMITS = {
    "max_model_calls": 4,
    "max_tool_calls": 4,
    "max_output_tokens": 256,
}


def _tools_list_stub(available: bool = True):
    async def stub(ref, payload, context):
        return {
            "tools": (
                [
                    {
                        "name": "repo_lookup",
                        "description": "Lookup repo info",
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


@pytest.mark.asyncio
async def test_execute_v1_tool_loop_and_mermaid(tmp_path: Path) -> None:
    calls = 0

    async def model_stub(ref, payload, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "tc-1",
                            "name": "repo_lookup",
                            "arguments": {"key": "demo"},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Итог по demo готов.",
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def tool_call_stub(ref, payload, context):
        return {"status": "ok", "content": '{"repo": "demo", "stars": 42}'}

    stubs = {
        "model": model_stub,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_call_stub,
    }
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state", ARTIFACT, stubs=stubs
    ) as harness:
        out = await harness.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент Серафима."},
                    {"role": "user", "content": "Проверь demo"},
                ],
                "invocation_context": None,
            },
            CallContext("run-1", "call-1", None),
        )
        assert out["text"] == "Итог по demo готов."
        assert out["model_calls"] == 2
        assert out["tool_calls"] == 1
        assert len(out["appended_messages"]) == 3

        mermaid = await harness.invoke("agent.graph.mermaid.v1", {})
        assert mermaid["engine"] == "langgraph"
        assert "call_model" in mermaid["mermaid"]
        assert "hitl_gate" in mermaid["mermaid"]


@pytest.mark.asyncio
async def test_budget_guards_enforce_limits(tmp_path: Path) -> None:
    async def loop_model(ref, payload, context):
        idx = len(payload["messages"])
        return {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": f"tc-{idx}", "name": "repo_lookup", "arguments": {}}
                ],
            },
            "finish_reason": "tool_calls",
        }

    async def tool_ok(ref, payload, context):
        return {"status": "ok", "content": "{}"}

    stubs = {
        "model": loop_model,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_ok,
    }
    async with PluginHarness(
        create,
        {"max_model_calls": 2, "max_tool_calls": 5, "max_output_tokens": 128},
        "agent",
        tmp_path / "state-model",
        ARTIFACT,
        stubs=stubs,
    ) as harness:
        with pytest.raises(ServiceError) as exc:
            await harness.invoke(
                "agent.execute.v1",
                {
                    "messages": [
                        {"role": "system", "content": "Ты ассистент Серафима."},
                        {"role": "user", "content": "loop"},
                    ],
                    "invocation_context": None,
                },
                CallContext("run-m", "c1", None),
            )
        assert exc.value.code == "agent_model_limit"

    async def big_batch(ref, payload, context):
        return {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "a", "name": "repo_lookup", "arguments": {}},
                    {"id": "b", "name": "repo_lookup", "arguments": {}},
                ],
            },
            "finish_reason": "tool_calls",
        }

    stubs["model"] = big_batch
    async with PluginHarness(
        create,
        {"max_model_calls": 3, "max_tool_calls": 1, "max_output_tokens": 128},
        "agent",
        tmp_path / "state-tool",
        ARTIFACT,
        stubs=stubs,
    ) as harness:
        with pytest.raises(ServiceError) as exc:
            await harness.invoke(
                "agent.execute.v1",
                {
                    "messages": [
                        {"role": "system", "content": "Ты ассистент Серафима."},
                        {"role": "user", "content": "batch"},
                    ],
                    "invocation_context": None,
                },
                CallContext("run-t", "c2", None),
            )
        assert exc.value.code == "agent_tool_limit"


@pytest.mark.asyncio
async def test_hitl_interrupt_persists_across_restart_and_resumes(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state-hitl"
    executed: list[str] = []

    async def model_stub(ref, payload, context):
        has_tool = any(m.get("role") == "tool" for m in payload["messages"])
        if not has_tool:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "tc-hitl", "name": "repo_lookup", "arguments": {}}
                    ],
                },
                "finish_reason": "tool_calls",
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Выполнено после подтверждения.",
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def tool_stub(ref, payload, context):
        executed.append(payload["name"])
        return {"status": "ok", "content": '{"done": true}'}

    stubs = {
        "model": model_stub,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_stub,
    }

    async with PluginHarness(
        create, LIMITS, "agent", state_dir, ARTIFACT, stubs=stubs
    ) as harness:
        paused = await harness.invoke(
            "agent.checkpoint.run.v1",
            {
                "thread_id": "thread-42",
                "messages": [
                    {"role": "system", "content": "Ты ассистент Серафима."},
                    {"role": "user", "content": "Вызови repo_lookup"},
                ],
                "invocation_context": None,
                "interrupt_before_tools": ["repo_lookup"],
            },
            CallContext("run-h1", "c1", None),
        )
        assert paused["status"] == "interrupted"
        assert paused["pending_tools"] == ["repo_lookup"]
        assert executed == []

    # Reopen plugin from SQLite checkpointer and resume.
    async with PluginHarness(
        create, LIMITS, "agent", state_dir, ARTIFACT, stubs=stubs
    ) as harness:
        resumed = await harness.invoke(
            "agent.checkpoint.resume.v1",
            {
                "thread_id": "thread-42",
                "decision": {"approved": True},
            },
            CallContext("run-h2", "c2", None),
        )
        assert resumed["status"] == "completed"
        assert executed == ["repo_lookup"]
        assert resumed["result"]["text"] == "Выполнено после подтверждения."


@pytest.mark.asyncio
async def test_hitl_resume_fails_closed_on_missing_or_non_bool_approved(
    tmp_path: Path,
) -> None:
    executed: list[str] = []

    async def model_stub(ref, payload, context):
        has_tool = any(m.get("role") == "tool" for m in payload["messages"])
        if not has_tool:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "tc-sec", "name": "repo_lookup", "arguments": {}}
                    ],
                },
                "finish_reason": "tool_calls",
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Отклонено.",
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def tool_stub(ref, payload, context):
        executed.append(payload["name"])
        return {"status": "ok", "content": "{}"}

    stubs = {
        "model": model_stub,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_stub,
    }
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state-hitl-fc", ARTIFACT, stubs=stubs
    ) as harness:
        paused = await harness.invoke(
            "agent.checkpoint.run.v1",
            {
                "thread_id": "thread-fc",
                "messages": [
                    {"role": "system", "content": "Ты ассистент Серафима."},
                    {"role": "user", "content": "Вызови repo_lookup"},
                ],
                "invocation_context": None,
                "interrupt_before_tools": ["repo_lookup"],
            },
            CallContext("run-fc-1", "c1", None),
        )
        assert paused["status"] == "interrupted"

        for bad_decision in ({}, {"approved": "false"}, {"approved": 1}):
            with pytest.raises(ServiceError) as exc:
                await harness.invoke(
                    "agent.checkpoint.resume.v1",
                    {"thread_id": "thread-fc", "decision": bad_decision},
                    CallContext("run-fc-bad", "c2", None),
                )
            assert exc.value.code == "bad_request"
        assert executed == []

        denied = await harness.invoke(
            "agent.checkpoint.resume.v1",
            {
                "thread_id": "thread-fc",
                "decision": {"approved": False, "reason": "denied"},
            },
            CallContext("run-fc-deny", "c3", None),
        )
        assert denied["status"] == "completed"
        assert executed == []


@pytest.mark.asyncio
async def test_unknown_tool_and_invalid_args_are_recoverable(tmp_path: Path) -> None:
    import json

    step = 0
    dispatched: list[str] = []

    async def model_stub(ref, payload, context):
        nonlocal step
        step += 1
        if step == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "u1", "name": "nonexistent_tool", "arguments": {}},
                        {
                            "id": "b1",
                            "name": "repo_lookup",
                            "arguments": {},
                            "arguments_error": "arguments инструмента не является корректным JSON",
                            "raw_arguments": "{bad",
                        },
                    ],
                },
                "finish_reason": "tool_calls",
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Recovered",
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def tool_stub(ref, payload, context):
        dispatched.append(payload["name"])
        return {"status": "ok", "content": "{}"}

    stubs = {
        "model": model_stub,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_stub,
    }
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state-rec", ARTIFACT, stubs=stubs
    ) as harness:
        out = await harness.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент."},
                    {"role": "user", "content": "Проверь"},
                ],
                "invocation_context": None,
            },
            CallContext("run-rec", "c1", None),
        )
    assert out["text"] == "Recovered"
    assert dispatched == []
    first_tool = json.loads(out["appended_messages"][1]["content"])
    second_tool = json.loads(out["appended_messages"][2]["content"])
    assert first_tool["code"] == "unknown_tool"
    assert first_tool["execution_state"] == "rejected_before_execution"
    assert second_tool["code"] == "invalid_tool_arguments"
    assert second_tool["execution_state"] == "rejected_before_execution"


@pytest.mark.asyncio
async def test_length_auto_continues_and_exhausts_non_fatally(tmp_path: Path) -> None:
    from serafima_plugin_sdk.agent_runtime import LENGTH_EXHAUSTED_FALLBACK

    step = 0
    executed: list[str] = []

    async def recover_model(ref, payload, context):
        nonlocal step
        step += 1
        if step == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "reasoning_content": "long reasoning",
                    "tool_calls": [],
                },
                "finish_reason": "length",
            }
        if step == 2:
            return {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "tc-after-len", "name": "repo_lookup", "arguments": {}}
                    ],
                },
                "finish_reason": "tool_calls",
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Completed after truncation.",
                "tool_calls": [],
            },
            "finish_reason": "stop",
        }

    async def tool_stub(ref, payload, context):
        executed.append(payload["name"])
        return {"status": "ok", "content": '{"ok": true}'}

    stubs = {
        "model": recover_model,
        "tools_list": _tools_list_stub(True),
        "tools_call": tool_stub,
    }
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state-len-rec", ARTIFACT, stubs=stubs
    ) as harness:
        out = await harness.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент."},
                    {"role": "user", "content": "Проверь"},
                ],
                "invocation_context": None,
            },
            CallContext("run-len-rec", "c1", None),
        )
    assert out["text"] == "Completed after truncation."
    assert out["model_calls"] == 3
    assert out["tool_calls"] == 1
    assert executed == ["repo_lookup"]
    assert all(m["role"] in ("assistant", "tool") for m in out["appended_messages"])

    partial_step = 0

    async def partial_exhaust_model(ref, payload, context):
        nonlocal partial_step
        partial_step += 1
        return {
            "message": {
                "role": "assistant",
                "content": f"Chunk {partial_step}",
                "tool_calls": [],
            },
            "finish_reason": "length",
        }

    stubs["model"] = partial_exhaust_model
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state-len-part", ARTIFACT, stubs=stubs
    ) as harness:
        out_part = await harness.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент."},
                    {"role": "user", "content": "Пиши"},
                ],
                "invocation_context": None,
            },
            CallContext("run-len-part", "c2", None),
        )
    assert out_part["text"] == "Chunk 1\nChunk 2\nChunk 3"
    assert out_part["model_calls"] == 3
    assert all(
        m["role"] in ("assistant", "tool") for m in out_part["appended_messages"]
    )

    async def empty_exhaust_model(ref, payload, context):
        return {
            "message": {
                "role": "assistant",
                "content": None,
                "reasoning_content": "still thinking",
                "tool_calls": [],
            },
            "finish_reason": "length",
        }

    stubs["model"] = empty_exhaust_model
    async with PluginHarness(
        create, LIMITS, "agent", tmp_path / "state-len-empty", ARTIFACT, stubs=stubs
    ) as harness:
        out_empty = await harness.invoke(
            "agent.execute.v1",
            {
                "messages": [
                    {"role": "system", "content": "Ты ассистент."},
                    {"role": "user", "content": "Думай"},
                ],
                "invocation_context": None,
            },
            CallContext("run-len-empty", "c3", None),
        )
    assert out_empty["text"] == LENGTH_EXHAUSTED_FALLBACK
    assert out_empty["model_calls"] == 3
    assert all(
        m["role"] in ("assistant", "tool") for m in out_empty["appended_messages"]
    )
