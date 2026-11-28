from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import cast

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[
    str, JsonValue
]
type JsonObject = dict[str, JsonValue]


def _validated_copy(value: JsonValue) -> JsonValue:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"число не является конечным: {value!r}")
        return float(value)
    if isinstance(value, list):
        return [_validated_copy(item) for item in value]
    if isinstance(value, dict):
        copy: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"ключ JSON должен быть строкой: {key!r}")
            copy[key] = _validated_copy(item)
        return copy
    raise ValueError(f"значение не является JSON: {type(value).__name__}")


def _checked_root(value: object) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"корень JSON должен быть объектом: {type(value).__name__}")


def json_copy(value: JsonObject) -> JsonObject:
    _checked_root(value)
    return cast(JsonObject, _validated_copy(value))


def canonical_json(value: JsonObject) -> str:
    _checked_root(value)
    return json.dumps(
        _validated_copy(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


@dataclass(frozen=True)
class CallContext:
    run_id: str
    call_id: str
    parent_call_id: str | None
