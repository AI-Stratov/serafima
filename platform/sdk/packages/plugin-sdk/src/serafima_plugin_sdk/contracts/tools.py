from __future__ import annotations

import re
from typing import Literal, cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, canonical_json

from . import _exact_keys

TOOL_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
INVOCATION_CONTEXT_MAX_BYTES = 8192
EXECUTION_STATES: tuple[str, ...] = (
    "rejected_before_execution",
    "ambiguous_execution_timeout",
    "failed_during_execution",
)
ExecutionState = Literal[
    "rejected_before_execution",
    "ambiguous_execution_timeout",
    "failed_during_execution",
]


def _nonempty(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} должен быть непустой строкой")
    return value


def _tool_name(value: object, where: str) -> str:
    name = _nonempty(value, where)
    if TOOL_NAME_PATTERN.fullmatch(name) is None:
        raise ConfigError(f"{where}: недопустимое имя инструмента: {name!r}")
    return name


def validate_tool_spec(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"name", "description", "input_schema"}, where)
    _tool_name(value["name"], f"{where}.name")
    _nonempty(value["description"], f"{where}.description")
    schema = value["input_schema"]
    if not isinstance(schema, dict):
        raise ConfigError(f"{where}.input_schema должен быть объектом")
    if schema.get("type") != "object":
        raise ConfigError(f"{where}.input_schema.type должен быть object")
    return cast(JsonObject, value)


def validate_tool_result(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    status = value.get("status")
    if status == "ok":
        _exact_keys(value, {"status", "content"}, where)
        if not isinstance(value["content"], str):
            raise ConfigError(f"{where}.content должен быть строкой")
    elif status == "error":
        required = {"status", "code", "message"}
        allowed = required | {"execution_state"}
        keys = set(value)
        missing = sorted(required - keys)
        unknown = sorted(keys - allowed)
        if missing:
            raise ConfigError(f"{where}: отсутствуют поля: {', '.join(missing)}")
        if unknown:
            raise ConfigError(f"{where}: неизвестные поля: {', '.join(unknown)}")
        _nonempty(value["code"], f"{where}.code")
        _nonempty(value["message"], f"{where}.message")
        if "execution_state" in value:
            exec_state = value["execution_state"]
            if not isinstance(exec_state, str) or exec_state not in EXECUTION_STATES:
                raise ConfigError(
                    f"{where}.execution_state должен быть одним из: "
                    f"{', '.join(EXECUTION_STATES)}"
                )
    else:
        raise ConfigError(f"{where}.status должен быть ok или error")
    return cast(JsonObject, value)


def validate_list_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"tools"}, where)
    tools = value["tools"]
    if not isinstance(tools, list):
        raise ConfigError(f"{where}.tools должен быть массивом")
    for index, item in enumerate(tools):
        validate_tool_spec(item, f"{where}.tools[{index}]")
    return cast(JsonObject, value)


def validate_call_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"name", "arguments", "tool_call_id"}, where)
    _tool_name(value["name"], f"{where}.name")
    if not isinstance(value["arguments"], dict):
        raise ConfigError(f"{where}.arguments должен быть объектом")
    _nonempty(value["tool_call_id"], f"{where}.tool_call_id")
    return cast(JsonObject, value)


def validate_invocation_context(value: object, where: str) -> JsonObject | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом или null")
    size = len(canonical_json(value).encode("utf-8"))
    if size > INVOCATION_CONTEXT_MAX_BYTES:
        raise ConfigError(
            f"{where} должен быть не длиннее {INVOCATION_CONTEXT_MAX_BYTES}"
            " canonical UTF-8 bytes"
        )
    return cast(JsonObject, value)


def validate_list_v1_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"invocation_context"}, where)
    validate_invocation_context(
        value["invocation_context"], f"{where}.invocation_context"
    )
    return cast(JsonObject, value)


def validate_call_v1_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value, {"name", "arguments", "tool_call_id", "invocation_context"}, where
    )
    _tool_name(value["name"], f"{where}.name")
    if not isinstance(value["arguments"], dict):
        raise ConfigError(f"{where}.arguments должен быть объектом")
    _nonempty(value["tool_call_id"], f"{where}.tool_call_id")
    validate_invocation_context(
        value["invocation_context"], f"{where}.invocation_context"
    )
    return cast(JsonObject, value)
