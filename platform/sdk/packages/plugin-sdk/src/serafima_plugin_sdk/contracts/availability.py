"""Closed contract for availability-aware tool discovery (tools.list.v2)."""

from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, canonical_json

from ._primitives import bounded_array as _array, strict_object as _object
from .assistant_sc import _id
from .tools import _tool_name, validate_list_v1_input, validate_tool_spec

validate_tools_list_v2_input = validate_list_v1_input


def validate_tools_list_v2_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"tools", "providers"}, where)
    tools = _array(output["tools"], where + ".tools", 512)
    providers = _array(output["providers"], where + ".providers", 64)
    names: set[str] = set()
    provider_ids: set[str] = set()
    available: list[str] = []
    for index, raw in enumerate(providers):
        row = _object(
            raw,
            {"provider_instance_id", "tool_names", "status", "reason"},
            f"{where}.providers[{index}]",
        )
        _id(row["provider_instance_id"], where + ".provider_instance_id")
        provider_id = cast(str, row["provider_instance_id"])
        if provider_id in provider_ids:
            raise ConfigError(f"{where}: provider повторяется")
        provider_ids.add(provider_id)
        local = row["tool_names"]
        if not isinstance(local, list) or not 1 <= len(local) <= 512:
            raise ConfigError(f"{where}: неверные tool_names")
        for item in local:
            name = _tool_name(item, where + ".tool_names")
            if name in names:
                raise ConfigError(f"{where}: инструмент имеет несколько владельцев")
            names.add(name)
        if len(names) > 512:
            raise ConfigError(f"{where}: слишком много инструментов")
        if row["status"] == "available":
            if row["reason"] is not None:
                raise ConfigError(f"{where}: available provider содержит ошибку")
            available.extend(cast(list[str], local))
        elif row["status"] == "unavailable":
            reason = _object(row["reason"], {"code", "area_id"}, where + ".reason")
            if reason["code"] == "read_deadline":
                if reason["area_id"] is not None:
                    raise ConfigError(f"{where}: read_deadline содержит area")
            elif reason["code"] in ("area_unavailable", "instance_unavailable"):
                _id(reason["area_id"], where + ".reason.area_id")
            else:
                raise ConfigError(f"{where}: неизвестная причина недоступности")
        else:
            raise ConfigError(f"{where}: неизвестный provider status")
    actual = [
        validate_tool_spec(raw, f"{where}.tools[{index}]")["name"]
        for index, raw in enumerate(tools)
    ]
    if actual != available:
        raise ConfigError(f"{where}: tools не совпадают с доступными providers")
    try:
        canonical_json(output).encode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise ConfigError(f"{where}: требуется UTF8 JSON") from exc
    return output
