"""LangGraph StateGraph agent engine with SQLite checkpoints, budget guard, and HITL interrupt."""

from __future__ import annotations

import json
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
    validate_execute_output,
    validate_execute_v1_input,
)


def _copy_history(messages: list[JsonObject]) -> list[JsonObject]:
    return [json_copy(item) for item in messages]


def _history_call_ids(messages: list[JsonObject]) -> list[str]:
    ids: list[str] = []
    for item in messages:
        if item.get("role") == "assistant":
            for call in cast("list[JsonObject]", item.get("tool_calls", [])):
                ids.append(cast(str, call["id"]))
    return ids


def _tool_result_json(result: JsonObject) -> str:
    return json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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
        self._runtime_contexts: dict[str, CallContext] = {}

    async def open(self) -> None:
        if self._graph is not None:
            return
        self._conn = await aiosqlite.connect(self._checkpoint_path)
        self._checkpointer = AsyncSqliteSaver(self._conn)
        await self._checkpointer.setup()
        self._graph = self._build_graph(self._checkpointer)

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
        run_id = state.get("run_id", "langgraph")
        active = self._runtime_contexts.get(run_id)
        if active is not None:
            return active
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
            tools = cast("list[JsonObject]", catalog["tools"])
            unavailable = sorted(
                {
                    cast(str, name)
                    for provider in cast(
                        "list[JsonObject]", catalog.get("providers", [])
                    )
                    if provider["status"] == "unavailable"
                    for name in cast("list[str]", provider["tool_names"])
                }
            )
            messages = _copy_history(state["messages"])
            if unavailable:
                notice = (
                    "Некоторые возможности сейчас недоступны. "
                    "Не считай работу или внешний эффект подтверждёнными."
                )
                if messages and messages[0]["role"] == "system":
                    messages[0]["content"] = (
                        cast(str, messages[0]["content"]) + "\n\n" + notice
                    )
                else:
                    messages.insert(0, {"role": "system", "content": notice})
            names: list[str] = []
            seen: set[str] = set()
            for spec in tools:
                name = cast(str, spec["name"])
                if name in seen:
                    raise ServiceError(
                        "tools_protocol_error",
                        f"дубликат имени инструмента: {name}",
                        {},
                    )
                seen.add(name)
                names.append(name)
            for name in unavailable:
                if name not in seen:
                    seen.add(name)
                    names.append(name)
            input_ids = _history_call_ids(messages)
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
            for item in batch:
                name = cast(str, item["name"])
                if name not in names:
                    raise ServiceError(
                        "model_protocol_error", f"неизвестный инструмент: {name}", {}
                    )
                call_id = cast(str, item["id"])
                if call_id in used_ids:
                    raise ServiceError(
                        "model_protocol_error", f"повтор tool_call_id: {call_id}", {}
                    )
                used_ids.add(call_id)
            if len(batch) > remaining:
                raise ServiceError(
                    "agent_tool_limit",
                    f"batch из {len(batch)} вызовов превышает остаток tools.call: {remaining}",
                    {},
                )
            return {"used_ids": list(used_ids)}

        async def hitl_gate(state: _GraphState) -> dict[str, Any]:
            guarded = set(state.get("interrupt_before_tools") or [])
            batch = state.get("pending_batch", [])
            flagged = [
                cast(str, item["name"])
                for item in batch
                if cast(str, item["name"]) in guarded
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
            if not isinstance(decision, dict):
                decision = {"approved": bool(decision)}
            return {"approved_decision": decision}

        async def execute_tools(state: _GraphState) -> dict[str, Any]:
            ctx = self._call_context_for(state)
            envelope = state.get("invocation_context")
            unavailable = set(state.get("unavailable_tools", []))
            batch = state.get("pending_batch", [])
            decision = state.get("approved_decision") or {"approved": True}
            approved = bool(decision.get("approved", True))
            reason = str(decision.get("reason") or "Отклонено оператором")
            messages = list(state["messages"])
            tool_calls = state.get("tool_calls", 0)
            for item in batch:
                name = cast(str, item["name"])
                if not approved:
                    result: JsonObject = {
                        "status": "error",
                        "code": "hitl_denied",
                        "message": reason,
                    }
                elif name in unavailable:
                    result = {
                        "status": "error",
                        "code": "unavailable",
                        "message": "Возможность временно недоступна",
                    }
                else:
                    result = await self._tools.call_v1(
                        name,
                        cast(JsonObject, item["arguments"]),
                        cast(str, item["id"]),
                        None if envelope is None else json_copy(envelope),
                        ctx,
                    )
                tool_calls += 1
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": cast(str, item["id"]),
                        "content": _tool_result_json(result),
                    }
                )
            return {
                "messages": messages,
                "tool_calls": tool_calls,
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
        try:
            validate_execute_output(output, "output", used_ids=input_ids)
        except ConfigError as exc:
            raise ServiceError("agent_protocol_error", str(exc), {}) from exc
        return output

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
            "messages": _copy_history(messages),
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
        self._runtime_contexts[context.run_id] = context
        try:
            result = await graph.ainvoke(initial, config=config)
        finally:
            self._runtime_contexts.pop(context.run_id, None)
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
        run_id = cast(str, snapshot.values.get("run_id", context.run_id))
        self._runtime_contexts[run_id] = context
        try:
            result = await graph.ainvoke(Command(resume=decision), config=config)
        finally:
            self._runtime_contexts.pop(run_id, None)
        return self._format_outcome(thread_id, result)

    def _format_outcome(self, thread_id: str, result: dict[str, Any]) -> JsonObject:
        raw_interrupts = result.get("__interrupt__")
        if raw_interrupts:
            first = raw_interrupts[0]
            value = getattr(first, "value", first)
            pending = (
                value.get("pending_tools", []) if isinstance(value, dict) else []
            )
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

    def mermaid(self) -> str:
        graph = self._require_graph()
        return str(graph.get_graph().draw_mermaid())
