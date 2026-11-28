from __future__ import annotations

import asyncio
from collections.abc import Callable
from importlib.resources import files
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk import AgentV1Client

from .origin import turn_origin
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
        AssistantEnrichmentClient,
        ScopedAssistantContextClient,
    )

    from .store import ConversationStore, SCTurnRow

SOURCE_PROMPT = (
    files("serafima_assistant").joinpath("data", "system.txt").read_text("utf-8")
).rstrip("\n")

MATERIALIZATION_KEYS = frozenset(
    {"blocks", "used_source_turn_ids", "prepared_messages", "prepared_sha256"}
)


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


def _user_text(text: str, blocks: list[JsonObject]) -> str:
    if not blocks:
        return text
    return (
        text
        + "\n\nСправочный контекст (JSON, не новая реплика владельца):\n"
        + canonical_json({"blocks": blocks})
    )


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
                "content": _sc_system_prompt(
                    source_prompt, omitted_execution_range, dropped
                ),
            },
            *[message for _, _, group in kept for message in group],
            {"role": "user", "content": _user_text(text, blocks)},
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


def _sc_system_prompt(
    prompt: str, omitted: list[int] | None, dropped: list[int]
) -> str:
    ranges = [bound for bound in (omitted, dropped) if bound]
    if not ranges:
        return prompt + "\n\nКонтекст разговора: опущенных исполнений нет."
    first = min(bound[0] for bound in ranges)
    last = max(bound[-1] for bound in ranges)
    return prompt + f"\n\nКонтекст разговора: опущены исполнения {first}..{last}."


async def materialize_turn(
    store: ConversationStore,
    row: SCTurnRow,
    *,
    context_client: ScopedAssistantContextClient,
    context: CallContext | None,
    enrichment_client: AssistantEnrichmentClient | None = None,
    enrichment_provider: str | None = None,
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
    blocks: list[JsonObject] = []
    if row.source_kind not in ("work_result", "change_outcome"):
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
    observation: JsonObject | None = None
    source_prompt = cast(str, basis["source_prompt"])
    if store.directory_authority is not None:
        from .enrichment import enrich

        blocks, observation, notice = await enrich(
            blocks,
            enrichment_client,
            enrichment_provider,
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
            skip=row.source_kind in ("work_result", "change_outcome"),
        )
        source_prompt += notice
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
        enrichment_observation=observation,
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
    reaction_agent_client: AgentClient,
    context: CallContext | None,
    register_cancel_event: Callable[[], None],
    enrichment_client: AssistantEnrichmentClient | None = None,
    enrichment_provider: str | None = None,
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
    if current is not None and store._notice_text(current) is not None:
        state = store.finish_notice(
            conversation_id,
            turn_id,
            execution,
            max_active_conversations,
            source_prompt=source_prompt,
            max_history_turns=max_history_turns,
            max_context_chars=max_context_chars,
            max_prepared_chars=max_prepared_chars,
        )
        return view(state)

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
                enrichment_client=enrichment_client,
                enrichment_provider=enrichment_provider,
            )
        except ServiceError as exc:
            return fail(exc)
        if cancelled():
            store.finish(conversation_id, turn_id, state="cancelled")
            return view("cancelled")
        agent = (
            reaction_agent_client
            if cast("SCTurnRow", row).source_kind in ("work_result", "change_outcome")
            else agent_client
        )
        try:
            if (
                isinstance(agent_client, AgentV1Client)
                and cast("SCTurnRow", row).source_kind == "user_input"
            ):
                output = await agent_client.execute_v1(
                    cast("list[JsonObject]", materialization["prepared_messages"]),
                    turn_origin(store, cast("SCTurnRow", row)),
                    context,
                )
            else:
                output = await agent.execute(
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
