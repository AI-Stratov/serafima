"""Closed contracts for confirmed directories and optional capabilities."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, canonical_json

from ._primitives import (
    bounded_array as _array,
    bounded_nonblank_text as _text,
    empty_object_input,
    strict_object as _object,
)
from .assistant import validate_collect_output
from .assistant_sc import _id, validate_conversation_ref, validate_sc_collect_input
from .tools import _tool_name, validate_tool_spec, validate_list_v1_input
from .workspace import validate_workspace_directory_output

DIRECTORY_MAX_BYTES = 1024 * 1024
DIRECTORY_MAX_CONVERSATIONS = 512


def _sha(value: object, where: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ConfigError(f"{where}: требуется SHA256")
    return value


def validate_directory_generation(value: object, where: str) -> str:
    try:
        parsed = uuid.UUID(cast(str, value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ConfigError(f"{where}: требуется canonical UUIDv4") from exc
    if str(parsed) != value or parsed.version != 4:
        raise ConfigError(f"{where}: требуется canonical UUIDv4")
    return cast(str, value)


def _revision(value: object, where: str) -> str:
    if (
        not isinstance(value, str)
        or re.fullmatch(r"ws[1-9][0-9]{0,18}", value) is None
        or int(value[2:]) > 2**63 - 1
    ):
        raise ConfigError(f"{where}: требуется revision wsN")
    return value


def validate_directory_scope(value: object, where: str) -> JsonObject:
    scope = _object(
        value,
        {
            "scope_version",
            "server_id",
            "issuer_instance_id",
            "reader_instance_id",
            "assistant_provider_instance_id",
            "default_conversation_id",
        },
        where,
    )
    if type(scope["scope_version"]) is not int or scope["scope_version"] != 1:
        raise ConfigError(f"{where}.scope_version: требуется версия1")
    for name in scope:
        if name != "scope_version":
            _id(scope[name], where + "." + name)
    return scope


def directory_scope_sha256(value: object) -> str:
    scope = validate_directory_scope(value, "scope")
    try:
        return hashlib.sha256(canonical_json(scope).encode("utf-8")).hexdigest()
    except (UnicodeError, ValueError) as exc:
        raise ConfigError("scope: неверный UTF8 JSON") from exc


def validate_assistant_directory_check_input(value: object, where: str) -> JsonObject:
    request = _object(value, {"conversation_refs"}, where)
    refs = _array(request["conversation_refs"], where + ".conversation_refs", 512)
    provider: object = None
    ids: set[str] = set()
    for index, raw in enumerate(refs):
        ref = validate_conversation_ref(raw, f"{where}.conversation_refs[{index}]")
        if provider is None:
            provider = ref["provider_instance_id"]
        name = cast(str, ref["conversation_id"])
        if ref["provider_instance_id"] != provider or name in ids:
            raise ConfigError(f"{where}: другой provider или повтор разговора")
        ids.add(name)
    return request


def validate_assistant_directory_check_output(value: object, where: str) -> JsonObject:
    output = _object(
        value,
        {
            "scope_sha256",
            "provider_instance_id",
            "assistant_generation",
            "missing_conversation_ids",
        },
        where,
    )
    _sha(output["scope_sha256"], where + ".scope_sha256")
    _id(output["provider_instance_id"], where + ".provider_instance_id")
    validate_directory_generation(
        output["assistant_generation"], where + ".assistant_generation"
    )
    missing = output["missing_conversation_ids"]
    if not isinstance(missing, list) or len(missing) > 512:
        raise ConfigError(f"{where}.missing_conversation_ids: неверный список")
    seen: set[str] = set()
    for item in missing:
        _id(item, where + ".missing_conversation_ids")
        name = cast(str, item)
        if name in seen:
            raise ConfigError(f"{where}: повтор missing conversation")
        seen.add(name)
    return output


def validate_directory_snapshot_body(value: object, where: str) -> JsonObject:
    output = _object(
        value,
        {
            "format",
            "scope",
            "scope_sha256",
            "workspace_generation",
            "assistant_generation",
            "directory",
        },
        where,
    )
    if output["format"] != "confirmed-conversations/1":
        raise ConfigError(f"{where}.format: неподдержанный формат")
    scope = validate_directory_scope(output["scope"], where + ".scope")
    digest = directory_scope_sha256(scope)
    if _sha(output["scope_sha256"], where + ".scope_sha256") != digest:
        raise ConfigError(f"{where}: scope hash не совпадает")
    validate_directory_generation(
        output["workspace_generation"], where + ".workspace_generation"
    )
    validate_directory_generation(
        output["assistant_generation"], where + ".assistant_generation"
    )
    directory = validate_workspace_directory_output(
        output["directory"], where + ".directory"
    )
    _revision(directory["resource_revision"], where + ".directory.resource_revision")
    if (
        directory["provider_instance_id"] != scope["assistant_provider_instance_id"]
        or directory["default_conversation_id"] != scope["default_conversation_id"]
    ):
        raise ConfigError(f"{where}: directory относится к другому scope")
    names = [
        cast(JsonObject, row["conversation_ref"])["conversation_id"]
        for row in cast(list[JsonObject], directory["conversations"])
    ]
    if names != sorted(cast(list[str], names)):
        raise ConfigError(f"{where}: directory не упорядочен")
    try:
        canonical_json(output).encode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise ConfigError(f"{where}: неверный UTF8 JSON") from exc
    return output


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    output: dict[str, object] = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("повтор JSON поля")
        output[key] = value
    return output


def _reject_constant(value: str) -> object:
    raise ValueError("неконечное JSON число")


def parse_directory_snapshot(value: object, where: str = "snapshot") -> JsonObject:
    output = _object(value, {"snapshot_json", "snapshot_sha256"}, where)
    raw = output["snapshot_json"]
    if not isinstance(raw, str):
        raise ConfigError(f"{where}.snapshot_json: требуется строка")
    try:
        encoded = raw.encode("utf-8")
    except UnicodeError as exc:
        raise ConfigError(f"{where}.snapshot_json: требуется UTF8") from exc
    if len(encoded) > DIRECTORY_MAX_BYTES:
        raise ConfigError(f"{where}.snapshot_json: превышен размер")
    if (
        _sha(output["snapshot_sha256"], where + ".snapshot_sha256")
        != hashlib.sha256(encoded).hexdigest()
    ):
        raise ConfigError(f"{where}: snapshot hash не совпадает")
    try:
        body = json.loads(
            raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
        return validate_directory_snapshot_body(body, where + ".body")
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ConfigError(f"{where}.snapshot_json: неверный JSON") from exc


def validate_directory_snapshot_output(value: object, where: str) -> JsonObject:
    parse_directory_snapshot(value, where)
    return cast(JsonObject, value)


def validate_directory_publication_ack(value: object, where: str) -> JsonObject:
    ack = _object(
        value,
        {
            "status",
            "scope_sha256",
            "workspace_generation",
            "assistant_generation",
            "resource_revision",
            "snapshot_sha256",
        },
        where,
    )
    if ack["status"] != "confirmed":
        raise ConfigError(f"{where}.status: требуется confirmed")
    for name in ("scope_sha256", "snapshot_sha256"):
        _sha(ack[name], where + "." + name)
    for name in ("workspace_generation", "assistant_generation"):
        validate_directory_generation(ack[name], where + "." + name)
    _revision(ack["resource_revision"], where + ".resource_revision")
    return ack


def directory_snapshot_ack(value: object) -> JsonObject:
    body = parse_directory_snapshot(value)
    return {
        "status": "confirmed",
        "scope_sha256": body["scope_sha256"],
        "workspace_generation": body["workspace_generation"],
        "assistant_generation": body["assistant_generation"],
        "resource_revision": cast(JsonObject, body["directory"])["resource_revision"],
        "snapshot_sha256": cast(JsonObject, value)["snapshot_sha256"],
    }


def validate_context_enrich_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"status", "blocks", "error"}, where)
    validate_collect_output({"blocks": output["blocks"]}, where)
    status = output["status"]
    if status == "available":
        if not output["blocks"] or output["error"] is not None:
            raise ConfigError(f"{where}: available enrichment не определён")
    elif status == "not_applicable":
        if output["blocks"] != [] or output["error"] is not None:
            raise ConfigError(f"{where}: not_applicable содержит контекст")
    elif status == "unavailable":
        error = _object(output["error"], {"code", "message"}, where + ".error")
        if output["blocks"] != [] or error["code"] != "unavailable":
            raise ConfigError(f"{where}: неверный unavailable enrichment")
        _text(error["message"], where + ".error.message", 1000)
    else:
        raise ConfigError(f"{where}: неизвестный enrichment status")
    try:
        canonical_json(output).encode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise ConfigError(f"{where}: требуется UTF8 JSON") from exc
    return output


validate_directory_snapshot_input = empty_object_input
validate_directory_refresh_input = empty_object_input
validate_context_enrich_input = validate_sc_collect_input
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
