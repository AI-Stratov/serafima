from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, JsonValue

from . import _exact_keys, _integer
from .tools import _nonempty, _tool_name, validate_tool_spec

FINISH_REASONS = ("stop", "tool_calls", "length", "filtered", "other")


def validate_tool_call(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    required = {"id", "name", "arguments"}
    allowed = required | {"arguments_error", "raw_arguments"}
    keys = set(value)
    missing = sorted(required - keys)
    unknown = sorted(keys - allowed)
    if missing:
        raise ConfigError(f"{where}: отсутствуют поля: {', '.join(missing)}")
    if unknown:
        raise ConfigError(f"{where}: неизвестные поля: {', '.join(unknown)}")
    _nonempty(value["id"], f"{where}.id")
    _tool_name(value["name"], f"{where}.name")
    if not isinstance(value["arguments"], dict):
        raise ConfigError(f"{where}.arguments должен быть объектом")
    if "arguments_error" in value:
        _nonempty(value["arguments_error"], f"{where}.arguments_error")
    if "raw_arguments" in value and not isinstance(value["raw_arguments"], str):
        raise ConfigError(f"{where}.raw_arguments должен быть строкой")
    return cast(JsonObject, value)


def validate_assistant(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    required = {"role", "content", "tool_calls"}
    allowed = required | {"reasoning_content"}
    keys = set(value)
    missing = sorted(required - keys)
    unknown = sorted(keys - allowed)
    if missing:
        raise ConfigError(f"{where}: отсутствуют поля: {', '.join(missing)}")
    if unknown:
        raise ConfigError(f"{where}: неизвестные поля: {', '.join(unknown)}")
    if value["role"] != "assistant":
        raise ConfigError(f"{where}.role должен быть assistant")
    content = value["content"]
    if content is not None and not isinstance(content, str):
        raise ConfigError(f"{where}.content должен быть строкой или null")
    if "reasoning_content" in value:
        reasoning = value["reasoning_content"]
        if reasoning is not None and not isinstance(reasoning, str):
            raise ConfigError(f"{where}.reasoning_content должен быть строкой или null")
    calls = value["tool_calls"]
    if not isinstance(calls, list):
        raise ConfigError(f"{where}.tool_calls должен быть массивом")
    for index, item in enumerate(calls):
        validate_tool_call(item, f"{where}.tool_calls[{index}]")
    return cast(JsonObject, value)


def validate_message(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    role = value.get("role")
    if role in ("system", "user"):
        _exact_keys(value, {"role", "content"}, where)
        _nonempty(value["content"], f"{where}.content")
    elif role == "assistant":
        return validate_assistant(value, where)
    elif role == "tool":
        _exact_keys(value, {"role", "tool_call_id", "content"}, where)
        _nonempty(value["tool_call_id"], f"{where}.tool_call_id")
        if not isinstance(value["content"], str):
            raise ConfigError(f"{where}.content должен быть строкой")
    else:
        raise ConfigError(f"{where}.role должен быть system, user, assistant или tool")
    return cast(JsonObject, value)


def validate_exchange(
    messages: list[JsonObject], start: int, used_ids: set[str], where: str
) -> None:
    index = start
    while index < len(messages):
        message = messages[index]
        if message["role"] == "tool":
            raise ConfigError(f"{where}[{index}]: tool вне ответа на вызов assistant")
        if message["role"] == "assistant":
            calls = cast("list[JsonObject]", message["tool_calls"])
            content = message["content"]
            if not calls and (not isinstance(content, str) or not content.strip()):
                raise ConfigError(
                    f"{where}[{index}]: assistant без вызовов требует непустой content"
                )
            expected = []
            for call in calls:
                call_id = cast(str, call["id"])
                if call_id in used_ids:
                    raise ConfigError(f"{where}: повтор tool_call_id: {call_id}")
                used_ids.add(call_id)
                expected.append(call_id)
            following = messages[index + 1 : index + 1 + len(expected)]
            closed = len(following) == len(expected) and all(
                item["role"] == "tool" and item["tool_call_id"] == call_id
                for item, call_id in zip(following, expected)
            )
            if not closed:
                raise ConfigError(
                    f"{where}: за assistant с вызовами должны следовать ровно их tool сообщения"
                )
            index += len(expected)
        index += 1


def validate_history(
    value: object, where: str, *, require_last_user: bool
) -> list[JsonObject]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{where} должен быть непустым массивом сообщений")
    messages = [
        validate_message(item, f"{where}[{index}]") for index, item in enumerate(value)
    ]
    if messages[0]["role"] != "system":
        raise ConfigError(f"{where} должен начинаться с system")
    if any(message["role"] == "system" for message in messages[1:]):
        raise ConfigError(f"{where}: system должен быть ровно один и первым")
    if not any(message["role"] == "user" for message in messages):
        raise ConfigError(f"{where}: требуется хотя бы один user")
    validate_exchange(messages, 1, set(), where)
    last_role = messages[-1]["role"]
    if require_last_user and last_role != "user":
        raise ConfigError(f"{where}: история должна заканчиваться user")
    if not require_last_user and last_role == "assistant":
        raise ConfigError(f"{where}: история должна заканчиваться user или tool")
    return messages


def validate_complete_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"messages", "tools", "max_output_tokens"}, where)
    validate_history(value["messages"], f"{where}.messages", require_last_user=False)
    tools = value["tools"]
    if not isinstance(tools, list):
        raise ConfigError(f"{where}.tools должен быть массивом")
    for index, item in enumerate(tools):
        validate_tool_spec(item, f"{where}.tools[{index}]")
    max_output_tokens = _integer(
        value["max_output_tokens"], f"{where}.max_output_tokens"
    )
    if max_output_tokens <= 0:
        raise ConfigError(f"{where}.max_output_tokens должен быть больше 0")
    return cast(JsonObject, value)


def validate_complete_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"message", "finish_reason"}, where)
    message = validate_assistant(value["message"], f"{where}.message")
    reason = value["finish_reason"]
    if reason not in FINISH_REASONS:
        raise ConfigError(
            f"{where}.finish_reason должен быть одним из: {', '.join(FINISH_REASONS)}"
        )
    calls = cast("list[JsonValue]", message["tool_calls"])
    content = message["content"]
    if reason == "stop" and (
        calls or not isinstance(content, str) or not content.strip()
    ):
        raise ConfigError(f"{where}: stop требует непустой content без tool_calls")
    if reason == "tool_calls" and not calls:
        raise ConfigError(f"{where}: tool_calls требует хотя бы один вызов")
    return cast(JsonObject, value)
