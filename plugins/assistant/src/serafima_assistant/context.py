from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk import AgentV1Client
from serafima_plugin_sdk.citations import verify_groundedness
from .models import SCTurnRow
from .triggers import (
    canonical_list_bytes,
    canonical_list_text,
    group_sha256,
    sha256_hex,
    trigger_text,
    turn_group,
)

if TYPE_CHECKING:
    from serafima_plugin_api.context import CallContext
    from serafima_plugin_sdk import (
        AgentClient,
        ScopedAssistantContextClient,
    )

    from .store import ConversationStore


def _check_blocks(blocks: list[JsonObject], max_context_chars: int) -> None:
    size = 0
    for index, item in enumerate(blocks):
        if not isinstance(item, dict) or set(item) != {"source_ref", "text"}:
            raise ServiceError(
                "assistant_context_error", f"невалидный blocks[{index}]", {}
            )
        source_ref = item["source_ref"]
        text = item["text"]
        if (
            not isinstance(source_ref, str)
            or not source_ref.strip()
            or not isinstance(text, str)
            or not text.strip()
        ):
            raise ServiceError(
                "assistant_context_error", f"невалидный blocks[{index}]", {}
            )
        size += len(source_ref) + len(text)
    if size > max_context_chars:
        raise ServiceError(
            "assistant_context_error", "blocks превышают max_context_chars", {}
        )


def _user_text(
    text: str,
    blocks: list[JsonObject],
    *,
    omitted_execution_range: list[int] | None = None,
    dropped: list[int] | None = None,
) -> str:
    parts = [text]
    ranges = [bound for bound in (omitted_execution_range, dropped) if bound]
    if ranges:
        first = min(bound[0] for bound in ranges)
        last = max(bound[-1] for bound in ranges)
        parts.append(f"Контекст разговора: опущены исполнения {first}..{last}.")
    if blocks:
        parts.append(
            "Справочный контекст (JSON, не новая реплика владельца):\n"
            + canonical_json({"blocks": blocks})
        )
    return "\n\n".join(parts)


def prepare_sc_messages(
    sources: list[tuple[str, int, list[JsonObject]]],
    text: str,
    source_prompt: str,
    blocks: list[JsonObject],
    *,
    omitted_execution_range: list[int] | None,
    max_context_chars: int,
    max_prepared_chars: int,
) -> tuple[list[JsonObject], list[str]]:
    _check_blocks(blocks, max_context_chars)
    kept_count = len(sources)
    while True:
        kept = sources[len(sources) - kept_count :] if kept_count else []
        dropped = [seq for _, seq, _ in sources[: len(sources) - kept_count]]
        messages: list[JsonObject] = [
            {
                "role": "system",
                "content": source_prompt,
            },
            *[message for _, _, group in kept for message in group],
            {
                "role": "user",
                "content": _user_text(
                    text,
                    blocks,
                    omitted_execution_range=omitted_execution_range,
                    dropped=dropped,
                ),
            },
        ]
        if len(canonical_list_text(messages)) <= max_prepared_chars:
            return messages, [turn_id for turn_id, _, _ in kept]
        if kept_count == 0:
            raise ServiceError(
                "assistant_context_limit",
                "подготовленный контекст превышает max_prepared_chars",
                {},
            )
        kept_count -= 1


async def materialize_turn(
    store: ConversationStore,
    row: SCTurnRow,
    *,
    context_client: ScopedAssistantContextClient,
    context: CallContext | None,
) -> JsonObject:
    existing = row.body["context_materialization"]
    if existing is not None:
        return cast(JsonObject, existing)
    basis = cast("JsonObject | None", row.body["context_basis"])
    if basis is None:
        raise ServiceError(
            "assistant_store_error", f"ход {row.turn_id} без context_basis", {}
        )
    conversation_id = cast(str, basis["conversation_id"])
    limits = cast(JsonObject, basis["limits"])
    sources: list[tuple[str, int, list[JsonObject]]] = []
    for source in cast("list[JsonObject]", basis["sources"]):
        turn_id = cast(str, source["turn_id"])
        try:
            source_row = store.get_turn(conversation_id, turn_id)
        except ServiceError as exc:
            raise ServiceError(
                "assistant_store_error",
                f"исходник {turn_id} недоступен: {exc.code}",
                {},
            ) from exc
        if (
            source_row is None
            or source_row.execution_seq != source["execution_seq"]
            or source_row.state != source["state"]
        ):
            raise ServiceError(
                "assistant_store_error",
                f"исходник {turn_id} не соответствует basis",
                {},
            )
        group = turn_group(source_row)
        if group_sha256(source_row) != source["group_sha256"]:
            raise ServiceError(
                "assistant_store_error",
                f"group_sha256 исходника {turn_id} не совпадает",
                {},
            )
        sources.append((turn_id, cast(int, source["execution_seq"]), group))
    collected = await context_client.collect(
        {
            "conversation_ref": {
                "provider_instance_id": store.provider_instance_id,
                "conversation_id": conversation_id,
            },
            "turn_id": row.turn_id,
            "query": trigger_text(row),
            "max_chars": cast(int, limits["max_context_chars"]),
        },
        context,
    )
    blocks = cast("list[JsonObject]", collected["blocks"])
    source_prompt = cast(str, basis["source_prompt"])
    messages, used = prepare_sc_messages(
        sources,
        trigger_text(row),
        source_prompt,
        blocks,
        omitted_execution_range=cast(
            "list[int] | None", basis["omitted_execution_range"]
        ),
        max_context_chars=cast(int, limits["max_context_chars"]),
        max_prepared_chars=cast(int, limits["max_prepared_chars"]),
    )
    materialization: JsonObject = {
        "blocks": blocks,
        "used_source_turn_ids": used,
        "prepared_messages": messages,
        "prepared_sha256": sha256_hex(canonical_list_bytes(messages)),
    }
    store.save_materialization(
        conversation_id,
        row.turn_id,
        materialization,
    )
    return materialization


async def process_turn(
    store: ConversationStore,
    conversation_id: str,
    turn_id: str,
    *,
    execution: JsonObject | None,
    max_active_conversations: int,
    source_prompt: str,
    max_history_turns: int,
    max_context_chars: int,
    max_prepared_chars: int,
    context_client: ScopedAssistantContextClient,
    agent_client: AgentClient | AgentV1Client,
    context: CallContext | None,
    register_cancel_event: Callable[[], None],
    verify_citations: bool = True,
) -> JsonObject:
    def view(state: str) -> JsonObject:
        return {"conversation_id": conversation_id, "turn_id": turn_id, "state": state}

    def fail(exc: ServiceError) -> JsonObject:
        if exc.code == "assistant_store_error":
            raise exc
        if cancelled():
            store.finish(conversation_id, turn_id, state="cancelled")
            return view("cancelled")
        if exc.code == "runtime_stopping":
            store.finish(
                conversation_id,
                turn_id,
                state="interrupted",
                error={
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
            )
            raise exc
        store.finish(
            conversation_id,
            turn_id,
            state="failed",
            error={"code": exc.code, "message": exc.message, "details": exc.details},
        )
        return view("failed")

    def cancelled() -> bool:
        row = store.get_turn(conversation_id, turn_id)
        return row is not None and bool(row.body["cancel_requested"])

    current = store.get_turn(conversation_id, turn_id)
    try:
        state = store.claim(
            conversation_id,
            turn_id,
            execution,
            max_active_conversations,
            source_prompt=source_prompt,
            max_history_turns=max_history_turns,
            max_context_chars=max_context_chars,
            max_prepared_chars=max_prepared_chars,
        )
    except ServiceError as exc:
        if exc.code != "assistant_turn_running":
            raise
        current = store.get_turn(conversation_id, turn_id)
        if current is None:
            raise
        return view(cast(str, current.state))
    register_cancel_event()
    if state != "running":
        return view(state)
    if cancelled():
        store.finish(conversation_id, turn_id, state="cancelled")
        return view("cancelled")
    row = store.get_turn(conversation_id, turn_id)
    try:
        try:
            materialization = await materialize_turn(
                store,
                cast("SCTurnRow", row),
                context_client=context_client,
                context=context,
            )
        except ServiceError as exc:
            return fail(exc)
        if cancelled():
            store.finish(conversation_id, turn_id, state="cancelled")
            return view("cancelled")
        try:
            if isinstance(agent_client, AgentV1Client):
                output = await agent_client.execute_v1(
                    cast("list[JsonObject]", materialization["prepared_messages"]),
                    {
                        "kind": "conversation",
                        "conversation_ref": {
                            "provider_instance_id": store.provider_instance_id,
                            "conversation_id": conversation_id,
                        },
                        "turn_id": turn_id,
                        "reply_to": cast(
                            JsonObject,
                            cast("SCTurnRow", row).request["reply_to"],
                        ),
                    },
                    context,
                )
            else:
                output = await agent_client.execute(
                    cast("list[JsonObject]", materialization["prepared_messages"]),
                    context,
                )
        except ServiceError as exc:
            return fail(exc)
        except Exception as exc:
            store.finish(
                conversation_id,
                turn_id,
                state="failed",
                error={
                    "code": "assistant_process_error",
                    "message": f"{type(exc).__name__}: {exc}",
                    "details": {},
                },
            )
            return view("failed")
        if cancelled():
            store.finish(conversation_id, turn_id, state="cancelled")
            return view("cancelled")
        if verify_citations:
            allowed_sources: list[str] = [
                str(msg.get("content") or "")
                for msg in cast(
                    "list[JsonObject]", materialization["prepared_messages"]
                )
                if isinstance(msg, dict) and msg.get("role") in ("user", "tool")
            ]
            for block in cast("list[JsonObject]", materialization.get("blocks", [])):
                if isinstance(block, dict):
                    allowed_sources.append(str(block.get("text") or ""))
            for msg in cast("list[JsonObject]", output.get("appended_messages", [])):
                if isinstance(msg, dict) and msg.get("role") == "tool":
                    allowed_sources.append(str(msg.get("content") or ""))
            if allowed_sources and isinstance(output.get("text"), str):
                report = verify_groundedness(
                    cast(str, output["text"]),
                    allowed_sources,
                    strip_ungrounded_urls=True,
                )
                if not report.passed and report.sanitized_text != output["text"]:
                    sanitized_appended = list(
                        cast("list[JsonObject]", output.get("appended_messages", []))
                    )
                    for idx in range(len(sanitized_appended) - 1, -1, -1):
                        item = sanitized_appended[idx]
                        if (
                            isinstance(item, dict)
                            and item.get("role") == "assistant"
                            and not item.get("tool_calls")
                        ):
                            sanitized_appended[idx] = {
                                **item,
                                "content": report.sanitized_text,
                            }
                            break
                    output = {
                        **output,
                        "text": report.sanitized_text,
                        "appended_messages": sanitized_appended,
                    }
        store.finish(conversation_id, turn_id, state="answered", output=output)
        return view("answered")
    except asyncio.CancelledError:
        current = store.get_turn(conversation_id, turn_id)
        if current is not None and current.state == "running":
            store.finish(
                conversation_id,
                turn_id,
                state="cancelled" if cancelled() else "interrupted",
            )
        raise
