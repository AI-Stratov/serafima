from __future__ import annotations

from collections.abc import Iterable
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys, _integer
from .models import validate_exchange, validate_history, validate_message
from .tools import _nonempty, validate_invocation_context


def validate_execute_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"messages"}, where)
    validate_history(value["messages"], f"{where}.messages", require_last_user=True)
    return cast(JsonObject, value)


def validate_execute_v1_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"messages", "invocation_context"}, where)
    validate_history(value["messages"], f"{where}.messages", require_last_user=True)
    validate_invocation_context(
        value["invocation_context"], f"{where}.invocation_context"
    )
    return cast(JsonObject, value)


def _history_call_ids(messages: list[JsonObject]) -> set[str]:
    return {
        cast(str, call["id"])
        for message in messages
        if message["role"] == "assistant"
        for call in cast("list[JsonObject]", message["tool_calls"])
    }


def validate_execute_output(
    value: object, where: str, used_ids: Iterable[str] = ()
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"text", "appended_messages", "model_calls", "tool_calls"},
        where,
    )
    text = _nonempty(value["text"], f"{where}.text")
    appended = value["appended_messages"]
    if not isinstance(appended, list) or not appended:
        raise ConfigError(
            f"{where}.appended_messages должен быть непустым массивом сообщений"
        )
    messages = [
        validate_message(item, f"{where}.appended_messages[{index}]")
        for index, item in enumerate(appended)
    ]
    if any(message["role"] in ("system", "user") for message in messages):
        raise ConfigError(
            f"{where}.appended_messages: допустимы только assistant и tool"
        )
    validate_exchange(messages, 0, set(used_ids), f"{where}.appended_messages")
    final = messages[-1]
    if final["role"] != "assistant" or final["tool_calls"]:
        raise ConfigError(
            f"{where}.appended_messages: должен заканчиваться assistant без вызовов"
        )
    if text != final["content"]:
        raise ConfigError(
            f"{where}.text должен совпадать с content финального assistant"
        )
    for name in ("model_calls", "tool_calls"):
        count = _integer(value[name], f"{where}.{name}")
        if count < 0:
            raise ConfigError(f"{where}.{name} не может быть отрицательным")
    return cast(JsonObject, value)
