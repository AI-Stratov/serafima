"""Shared zero-dependency protocol helpers for agent execution engines."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy

from .contracts.agent import validate_execute_output

AGENT_LIMIT_KEYS = ("max_model_calls", "max_tool_calls", "max_output_tokens")
MAX_LENGTH_CONTINUATIONS = 2
LENGTH_CONTINUE_TEXT_PROMPT = (
    "Your previous response was truncated at the output token limit. "
    "Continue concisely from where you stopped and finish without repeating "
    "what you already wrote."
)
LENGTH_CONTINUE_EMPTY_PROMPT = (
    "Your previous turn hit the output token limit before completing a response "
    "or tool call. Keep your reasoning brief and emit either a smaller tool call "
    "or a concise final answer now."
)
LENGTH_EXHAUSTED_FALLBACK = "Response stopped after reaching the output token limit."
UNAVAILABLE_NOTICE = (
    "Некоторые возможности сейчас недоступны. "
    "Не считай работу или внешний эффект подтверждёнными."
)


def parse_agent_limits(config: JsonObject) -> dict[str, int]:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = sorted(set(config) - set(AGENT_LIMIT_KEYS))
    if unknown:
        raise ConfigError(f"неизвестные ключи config: {', '.join(unknown)}")
    missing = sorted(set(AGENT_LIMIT_KEYS) - set(config))
    if missing:
        raise ConfigError(f"отсутствуют ключи config: {', '.join(missing)}")
    limits: dict[str, int] = {}
    for key in AGENT_LIMIT_KEYS:
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigError(f"config.{key} должен быть положительным целым числом")
        limits[key] = value
    return limits


def copy_history(messages: list[JsonObject]) -> list[JsonObject]:
    return [json_copy(item) for item in messages]


def history_call_ids(messages: list[JsonObject]) -> list[str]:
    ids: list[str] = []
    for item in messages:
        if item.get("role") == "assistant":
            for call in cast("list[JsonObject]", item.get("tool_calls", [])):
                ids.append(cast(str, call["id"]))
    return ids


def tool_result_json(result: JsonObject) -> str:
    return json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def extract_stream_target(envelope: JsonObject | None) -> JsonObject | None:
    if not isinstance(envelope, dict) or envelope.get("kind") != "conversation":
        return None
    conv_ref = envelope.get("conversation_ref")
    turn_id = envelope.get("turn_id")
    if isinstance(conv_ref, dict):
        conv_id = conv_ref.get("conversation_id")
        if (
            isinstance(conv_id, str)
            and conv_id
            and isinstance(turn_id, str)
            and turn_id
        ):
            return {"conversation_id": conv_id, "turn_id": turn_id}
    return None


def prepare_agent_catalog(
    messages: list[JsonObject], catalog: JsonObject
) -> tuple[list[JsonObject], list[JsonObject], list[str], list[str]]:
    tools = cast("list[JsonObject]", catalog["tools"])
    unavailable = sorted(
        {
            cast(str, name)
            for provider in cast("list[JsonObject]", catalog.get("providers", []))
            if provider["status"] == "unavailable"
            for name in cast("list[str]", provider["tool_names"])
        }
    )
    prepared = copy_history(messages)
    if unavailable:
        last_user_idx = next(
            (
                idx
                for idx in range(len(prepared) - 1, -1, -1)
                if prepared[idx]["role"] == "user"
            ),
            None,
        )
        if last_user_idx is not None:
            prepared[last_user_idx]["content"] = (
                cast(str, prepared[last_user_idx]["content"])
                + "\n\n"
                + UNAVAILABLE_NOTICE
            )
        else:
            prepared.append({"role": "user", "content": UNAVAILABLE_NOTICE})
    names: list[str] = []
    seen: set[str] = set()
    for spec in tools:
        name = cast(str, spec["name"])
        if name in seen:
            raise ServiceError(
                "tools_protocol_error", f"дубликат имени инструмента: {name}", {}
            )
        seen.add(name)
        names.append(name)
    for name in unavailable:
        if name not in seen:
            seen.add(name)
            names.append(name)
    return prepared, tools, names, unavailable


def preflight_tool_batch(
    batch: list[JsonObject],
    names: set[str],
    used_ids: set[str],
    remaining: int,
) -> None:
    _ = names
    for item in batch:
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


def unknown_tool_result(
    name: str, available_names: Sequence[str] | set[str] | None = None
) -> JsonObject:
    msg = f"Неизвестный инструмент: {name}"
    if available_names:
        sample = ", ".join(sorted(available_names)[:25])
        msg = f"{msg}. Доступные инструменты: {sample}"
    return {
        "status": "error",
        "code": "unknown_tool",
        "message": msg,
        "execution_state": "rejected_before_execution",
    }


def invalid_tool_arguments_result(name: str, error: str) -> JsonObject:
    return {
        "status": "error",
        "code": "invalid_tool_arguments",
        "message": f"Некорректные аргументы инструмента {name}: {error}",
        "execution_state": "rejected_before_execution",
    }


def unavailable_tool_result() -> JsonObject:
    return {
        "status": "error",
        "code": "unavailable",
        "message": "Возможность временно недоступна",
        "execution_state": "rejected_before_execution",
    }


def taint_tracking_enabled(envelope: JsonObject | None) -> bool:
    if not isinstance(envelope, dict):
        return False
    return any(key in envelope for key in ("trusted_intent", "taint", "track_taint"))


def initial_taint_sources(envelope: JsonObject | None) -> list[str]:
    if not isinstance(envelope, dict):
        return []
    raw_taint = envelope.get("taint")
    if isinstance(raw_taint, dict):
        raw_sources = raw_taint.get("sources")
        if isinstance(raw_sources, list):
            return [
                item for item in raw_sources if isinstance(item, str) and item.strip()
            ]
    return []


def with_taint(
    envelope: JsonObject | None, taint_sources: list[str]
) -> JsonObject | None:
    if envelope is None:
        return None
    if not taint_sources or not taint_tracking_enabled(envelope):
        return json_copy(envelope)
    updated = json_copy(envelope)
    updated["taint"] = {
        "tainted": True,
        "sources": list(taint_sources),
        "min_trust_tier": "untrusted_ext",
    }
    return updated


def append_length_continuation(
    messages: list[JsonObject], partial_text: str | None
) -> list[JsonObject]:
    updated = list(messages)
    if partial_text is not None:
        updated.append({"role": "assistant", "content": partial_text, "tool_calls": []})
        updated.append({"role": "user", "content": LENGTH_CONTINUE_TEXT_PROMPT})
        return updated
    if updated and updated[-1].get("role") == "user":
        last_content = updated[-1].get("content")
        if last_content in (LENGTH_CONTINUE_EMPTY_PROMPT, LENGTH_CONTINUE_TEXT_PROMPT):
            updated[-1] = {"role": "user", "content": LENGTH_CONTINUE_EMPTY_PROMPT}
            return updated
    updated.append({"role": "user", "content": LENGTH_CONTINUE_EMPTY_PROMPT})
    return updated


def merge_length_partials(partials: Sequence[str], final_text: str) -> str:
    parts = [part for part in partials if part]
    if final_text:
        parts.append(final_text)
    return "\n".join(parts)


def finalize_length_text(partials: Sequence[str]) -> str:
    merged = "\n".join(part for part in partials if part)
    return merged if merged.strip() else LENGTH_EXHAUSTED_FALLBACK


def finalize_execute_output(
    output: JsonObject, input_ids: set[str] | list[str]
) -> JsonObject:
    try:
        validate_execute_output(output, "output", used_ids=set(input_ids))
    except ConfigError as exc:
        raise ServiceError("agent_protocol_error", str(exc), {}) from exc
    return output
