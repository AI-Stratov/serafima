"""LangGraph StateGraph agent engine with SQLite checkpoints, budget guard, and HITL interrupt."""

from __future__ import annotations

import contextvars
from typing import Any, Literal, TypedDict, cast

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from serafima_plugin_api import CallContext, ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import (
    ModelClient,
    ToolsV2Client,
    validate_execute_v1_input,
)
from serafima_plugin_sdk.agent_runtime import (
    copy_history,
    extract_stream_target,
    finalize_execute_output,
    history_call_ids,
    initial_taint_sources,
    invalid_tool_arguments_result,
    preflight_tool_batch,
    prepare_agent_catalog,
    taint_tracking_enabled,
    tool_result_json,
    unavailable_tool_result,
    unknown_tool_result,
    with_taint,
)


class _GraphState(TypedDict, total=False):
    messages: list[JsonObject]
    base_index: int
    input_ids: list[str]
    used_ids: list[str]
    tools: list[JsonObject]
    tool_names: list[str]
    unavailable_tools: list[str]
    invocation_context: JsonObject | None
    interrupt_before_tools: list[str]
    pending_batch: list[JsonObject]
    approved_decision: dict[str, Any] | None
    model_calls: int
    tool_calls: int
    max_model_calls: int
    max_tool_calls: int
    max_output_tokens: int
    finish_reason: str
    output_text: str
    run_id: str
    call_id: str
    parent_call_id: str | None


class LangGraphAgentService:
    """Implements agent.execute.v1, checkpoint run/resume, and Mermaid topology export."""

    def __init__(
        self,
        model: ModelClient,
        tools: ToolsV2Client,
        max_model_calls: int,
        max_tool_calls: int,
        max_output_tokens: int,
        checkpoint_path: str,
    ) -> None:
        self._model = model
        self._tools = tools
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._max_output_tokens = max_output_tokens
        self._checkpoint_path = checkpoint_path
        self._conn: aiosqlite.Connection | None = None
        self._checkpointer: AsyncSqliteSaver | None = None
        self._graph: Any = None
        self._active_context: contextvars.ContextVar[CallContext | None] = (
            contextvars.ContextVar("serafima_langgraph_call_context", default=None)
        )

    async def open(self) -> None:
        if self._graph is not None:
            return
        conn = await aiosqlite.connect(self._checkpoint_path)
        try:
            checkpointer = AsyncSqliteSaver(conn)
            await checkpointer.setup()
            graph = self._build_graph(checkpointer)
        except BaseException:
            await conn.close()
            raise
        self._conn = conn
        self._checkpointer = checkpointer
        self._graph = graph

    async def close(self) -> None:
        self._graph = None
        self._checkpointer = None
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_graph(self) -> Any:
        if self._graph is None:
            raise ServiceError("unavailable", "agent-langgraph не открыт", {})
        return self._graph

    def _call_context_for(self, state: _GraphState) -> CallContext:
        active = self._active_context.get()
        if active is not None:
            return active
        run_id = state.get("run_id", "langgraph")
        return CallContext(
            run_id=run_id,
            call_id=state.get("call_id", "langgraph-call"),
            parent_call_id=state.get("parent_call_id"),
        )

    def _build_graph(self, checkpointer: AsyncSqliteSaver) -> Any:
        builder: StateGraph = StateGraph(_GraphState)

        async def prepare_context(state: _GraphState) -> dict[str, Any]:
            ctx = self._call_context_for(state)
            envelope = state.get("invocation_context")
            catalog = await self._tools.list_v2(
                None if envelope is None else json_copy(envelope), ctx
            )
            messages, tools, names, unavailable = prepare_agent_catalog(
                state["messages"], catalog
            )
            input_ids = history_call_ids(messages)
            return {
                "messages": messages,
                "base_index": len(messages),
                "input_ids": input_ids,
                "used_ids": list(input_ids),
                "tools": tools,
                "tool_names": names,
                "unavailable_tools": unavailable,
            }

        async def call_model(state: _GraphState) -> dict[str, Any]:
            model_calls = state.get("model_calls", 0)
            max_model = state["max_model_calls"]
            if model_calls >= max_model:
                raise ServiceError(
                    "agent_model_limit",
                    f"исчерпан лимит model.complete: {max_model}",
                    {},
                )
            ctx = self._call_context_for(state)
            tool_calls = state.get("tool_calls", 0)
            max_tool = state["max_tool_calls"]
            tools_for_call = state["tools"] if tool_calls < max_tool else []
            response = await self._model.complete(
                state["messages"],
                tools_for_call,
                state["max_output_tokens"],
                ctx,
                stream_target=extract_stream_target(state.get("invocation_context")),
            )
            message = cast(JsonObject, response["message"])
            reason = cast(str, response["finish_reason"])
            messages = [*state["messages"], message]
            if reason == "stop":
                return {
                    "messages": messages,
                    "model_calls": model_calls + 1,
                    "finish_reason": "stop",
                    "pending_batch": [],
                    "output_text": cast(str, message["content"]),
                }
            if reason != "tool_calls":
                raise ServiceError(
                    "model_incomplete", f"модель не завершила ответ: {reason}", {}
                )
            batch = cast("list[JsonObject]", message["tool_calls"])
            return {
                "messages": messages,
                "model_calls": model_calls + 1,
                "finish_reason": "tool_calls",
                "pending_batch": batch,
            }

        def route_after_model(
            state: _GraphState,
        ) -> Literal["budget_guard", "finalize"]:
            if state.get("finish_reason") == "stop":
                return "finalize"
            return "budget_guard"

        async def budget_guard(state: _GraphState) -> dict[str, Any]:
            batch = state.get("pending_batch", [])
            names = set(state.get("tool_names", []))
            used_ids = set(state.get("used_ids", []))
            remaining = state["max_tool_calls"] - state.get("tool_calls", 0)
            preflight_tool_batch(batch, names, used_ids, remaining)
            return {"used_ids": list(used_ids)}

        async def hitl_gate(state: _GraphState) -> dict[str, Any]:
            guarded = set(state.get("interrupt_before_tools") or [])
            known_names = set(state.get("tool_names", []))
            batch = state.get("pending_batch", [])
            flagged = [
                cast(str, item["name"])
                for item in batch
                if cast(str, item["name"]) in guarded
                and cast(str, item["name"]) in known_names
                and not item.get("arguments_error")
            ]
            if not flagged:
                return {"approved_decision": {"approved": True}}
            decision = interrupt(
                {
                    "kind": "hitl_tool_approval",
                    "pending_tools": flagged,
                    "tool_calls": batch,
                }
            )
            if not isinstance(decision, dict) or decision.get("approved") is not True:
                reason = (
                    str(decision.get("reason"))
                    if isinstance(decision, dict) and decision.get("reason")
                    else "Отклонено оператором"
                )
                return {"approved_decision": {"approved": False, "reason": reason}}
            return {"approved_decision": decision}

        async def execute_tools(state: _GraphState) -> dict[str, Any]:
            ctx = self._call_context_for(state)
            envelope = state.get("invocation_context")
            known_names = set(state.get("tool_names", []))
            unavailable = set(state.get("unavailable_tools", []))
            batch = state.get("pending_batch", [])
            decision = state.get("approved_decision")
            approved = isinstance(decision, dict) and decision.get("approved") is True
            reason = (
                str(decision.get("reason") or "Отклонено оператором")
                if isinstance(decision, dict)
                else "Отклонено оператором"
            )
            messages = list(state["messages"])
            tool_calls = state.get("tool_calls", 0)
            track_taint = taint_tracking_enabled(envelope)
            taint_sources = initial_taint_sources(envelope)
            for item in batch:
                name = cast(str, item["name"])
                args_error = item.get("arguments_error")
                if isinstance(args_error, str) and args_error:
                    result: JsonObject = invalid_tool_arguments_result(name, args_error)
                elif not approved:
                    result = {
                        "status": "error",
                        "code": "hitl_denied",
                        "message": reason,
                    }
                elif name in unavailable:
                    result = unavailable_tool_result()
                elif name not in known_names:
                    result = unknown_tool_result(
                        name, sorted(known_names - unavailable)
                    )
                else:
                    call_env = (
                        with_taint(envelope, taint_sources)
                        if track_taint
                        else (None if envelope is None else json_copy(envelope))
                    )
                    result = await self._tools.call_v1(
                        name,
                        cast(JsonObject, item["arguments"]),
                        cast(str, item["id"]),
                        call_env,
                        ctx,
                    )
                    if (
                        track_taint
                        and result.get("status") == "ok"
                        and name not in taint_sources
                    ):
                        taint_sources.append(name)
                tool_calls += 1
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": cast(str, item["id"]),
                        "content": tool_result_json(result),
                    }
                )
            next_envelope = (
                with_taint(envelope, taint_sources)
                if track_taint and taint_sources
                else envelope
            )
            return {
                "messages": messages,
                "tool_calls": tool_calls,
                "invocation_context": next_envelope,
                "pending_batch": [],
                "approved_decision": None,
            }

        async def finalize(state: _GraphState) -> dict[str, Any]:
            return {"output_text": cast(str, state["messages"][-1]["content"])}

        builder.add_node("prepare_context", prepare_context)
        builder.add_node("call_model", call_model)
        builder.add_node("budget_guard", budget_guard)
        builder.add_node("hitl_gate", hitl_gate)
        builder.add_node("execute_tools", execute_tools)
        builder.add_node("finalize", finalize)

        builder.set_entry_point("prepare_context")
        builder.add_edge("prepare_context", "call_model")
        builder.add_conditional_edges(
            "call_model",
            route_after_model,
            {"budget_guard": "budget_guard", "finalize": "finalize"},
        )
        builder.add_edge("budget_guard", "hitl_gate")
        builder.add_edge("hitl_gate", "execute_tools")
        builder.add_edge("execute_tools", "call_model")
        builder.add_edge("finalize", END)

        return builder.compile(checkpointer=checkpointer)

    def _to_execute_output(self, final_state: _GraphState) -> JsonObject:
        base = final_state["base_index"]
        input_ids = set(final_state["input_ids"])
        output: JsonObject = {
            "text": final_state["output_text"],
            "appended_messages": final_state["messages"][base:],
            "model_calls": final_state["model_calls"],
            "tool_calls": final_state["tool_calls"],
        }
        return finalize_execute_output(output, input_ids)

    async def execute_v1(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            validate_execute_v1_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        outcome = await self.run_checkpointed(
            messages=cast("list[JsonObject]", payload["messages"]),
            invocation_context=cast("JsonObject | None", payload["invocation_context"]),
            thread_id=context.run_id,
            interrupt_before_tools=[],
            context=context,
        )
        if outcome["status"] != "completed":
            raise ServiceError(
                "agent_protocol_error",
                "неожиданная приостановка в agent.execute.v1",
                {},
            )
        return cast(JsonObject, outcome["result"])

    async def run_checkpointed(
        self,
        *,
        messages: list[JsonObject],
        invocation_context: JsonObject | None,
        thread_id: str,
        interrupt_before_tools: list[str],
        context: CallContext,
    ) -> JsonObject:
        graph = self._require_graph()
        config = {"configurable": {"thread_id": thread_id}}
        initial: _GraphState = {
            "messages": copy_history(messages),
            "invocation_context": (
                None if invocation_context is None else json_copy(invocation_context)
            ),
            "interrupt_before_tools": list(interrupt_before_tools),
            "pending_batch": [],
            "model_calls": 0,
            "tool_calls": 0,
            "max_model_calls": self._max_model_calls,
            "max_tool_calls": self._max_tool_calls,
            "max_output_tokens": self._max_output_tokens,
            "run_id": context.run_id,
            "call_id": context.call_id,
            "parent_call_id": context.parent_call_id,
        }
        token = self._active_context.set(context)
        try:
            result = await graph.ainvoke(initial, config=config)
        finally:
            self._active_context.reset(token)
        return self._format_outcome(thread_id, result)

    async def resume(
        self,
        *,
        thread_id: str,
        decision: JsonObject,
        context: CallContext,
    ) -> JsonObject:
        graph = self._require_graph()
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await graph.aget_state(config)
        if not snapshot.values:
            raise ServiceError(
                "not_found", f"checkpoint не найден для thread_id: {thread_id}", {}
            )
        token = self._active_context.set(context)
        try:
            result = await graph.ainvoke(Command(resume=decision), config=config)
        finally:
            self._active_context.reset(token)
        return self._format_outcome(thread_id, result)

    def _format_outcome(self, thread_id: str, result: dict[str, Any]) -> JsonObject:
        raw_interrupts = result.get("__interrupt__")
        if raw_interrupts:
            first = raw_interrupts[0]
            value = getattr(first, "value", first)
            pending = value.get("pending_tools", []) if isinstance(value, dict) else []
            return {
                "status": "interrupted",
                "thread_id": thread_id,
                "pending_tools": pending,
                "interrupt": value if isinstance(value, dict) else {"value": value},
            }
        return {
            "status": "completed",
            "thread_id": thread_id,
            "result": self._to_execute_output(cast(_GraphState, result)),
        }

    async def list_interrupted_checkpoints(self) -> list[JsonObject]:
        self._require_graph()
        if self._conn is None:
            return []
        cursor = await self._conn.execute(
            "SELECT DISTINCT thread_id FROM writes WHERE channel = '__interrupt__' ORDER BY thread_id"
        )
        rows = await cursor.fetchall()
        graph = self._require_graph()
        items: list[JsonObject] = []
        for (thread_id,) in rows:
            tid = str(thread_id)
            snap = await graph.aget_state({"configurable": {"thread_id": tid}})
            if not getattr(snap, "interrupts", ()):
                continue
            first = snap.interrupts[0]
            val = getattr(first, "value", first)
            pending = (
                list(val.get("pending_tools", [])) if isinstance(val, dict) else []
            )
            items.append({"thread_id": tid, "pending_tools": pending})
        return items

    def mermaid(self) -> str:
        graph = self._require_graph()
        return str(graph.get_graph().draw_mermaid())
