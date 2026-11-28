"""Closed source, route and ingress contracts for routed code changes."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject

from . import change as c
from . import change_execution as e
from . import _change_shapes
from ._change_validation import finalize
from ._change_validation import _format
from .assistant_ar import validate_conversation_origin
from .assistant_sc import _id, validate_conversation_ref
from .availability import (
    directory_scope_sha256,
    validate_directory_generation,
    validate_directory_scope,
)
from .delivery import validate_target
from .workspace import (
    _object,
    _text,
    validate_workspace_project,
    validate_workspace_revision,
)

INGRESS_MAX_BYTES = 262144
SOURCES_MAX_ENTRIES = 256
SOURCES_PAGE_SIZE = 32


def validate_change_verifier_artifact(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(_change_shapes._shape_package_identity(value, where), where)


def _require(condition: bool, where: str, reason: str) -> None:
    if not condition:
        raise ConfigError(f"{where}: {reason}")


def _bounded(
    value: JsonObject, where: str, maximum: int = INGRESS_MAX_BYTES
) -> JsonObject:
    _require(len(e.canonical_change_bytes(value)) <= maximum, where, "JSON byte limit")
    return value


def _sha(value: object, where: str) -> str:
    _require(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
        where,
        "SHA256 required",
    )
    return cast(str, value)


def _name(value: object, where: str) -> str:
    _require(
        isinstance(value, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) is not None,
        where,
        "identifier required",
    )
    return cast(str, value)


def _key(value: object, where: str) -> JsonObject:
    return cast(JsonObject, c.validate_lookup_input({"key": value}, where)["key"])


def _work_ref(value: object, where: str) -> JsonObject:
    return cast(
        JsonObject, c.validate_read_input({"work_ref": value}, where)["work_ref"]
    )


def _paths(value: object, where: str) -> list[JsonObject]:
    _require(
        isinstance(value, list) and len(value) <= 64, where, "0..64 roots required"
    )
    rows = cast(list[JsonObject], value)
    seen: set[str] = set()
    for index, raw in enumerate(rows):
        row = _object(raw, {"path", "recursive"}, f"{where}[{index}]")
        path = _text(row["path"], where + ".path", 512)
        _format(path, "path", where + ".path")
        _require(
            type(row["recursive"]) is bool and path not in seen,
            where,
            "duplicate root or invalid recursive flag",
        )
        seen.add(path)
    return rows


def validate_change_authority(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {"scope", "scope_sha256", "workspace_generation", "assistant_generation"},
        where,
    )
    scope = validate_directory_scope(row["scope"], where + ".scope")
    _require(
        _sha(row["scope_sha256"], where + ".scope_sha256")
        == directory_scope_sha256(scope),
        where,
        "scope hash mismatch",
    )
    for name in ("workspace_generation", "assistant_generation"):
        validate_directory_generation(row[name], where + "." + name)
    return _bounded(row, where)


def validate_change_source_ref(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value, {"source_id", "policy_sha256", "repository_id", "commit_sha"}, where
    )
    _name(row["source_id"], where + ".source_id")
    _sha(row["policy_sha256"], where + ".policy_sha256")
    e.validate_source(
        {"repository_id": row["repository_id"], "commit_sha": row["commit_sha"]}, where
    )
    return _bounded(row, where)


def validate_change_source_policy(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {
            "source_id",
            "project_id",
            "repository_id",
            "commit_sha",
            "write_roots",
            "review_roots",
            "checks_profile",
            "execution_profile",
            "execution_provider_instance_id",
            "executor_sha256",
            "verifier_provider_instance_id",
            "authority",
        },
        where,
    )
    _name(row["source_id"], where + ".source_id")
    if row["project_id"] is not None:
        _id(row["project_id"], where + ".project_id")
    e.validate_source(
        {"repository_id": row["repository_id"], "commit_sha": row["commit_sha"]}, where
    )
    for name in ("write_roots", "review_roots"):
        _paths(row[name], where + "." + name)
    for name in ("checks_profile", "execution_profile"):
        e.validate_profile_ref(row[name], where + "." + name)
    for name in ("execution_provider_instance_id", "verifier_provider_instance_id"):
        _id(row[name], where + "." + name)
    _sha(row["executor_sha256"], where + ".executor_sha256")
    validate_change_authority(row["authority"], where + ".authority")
    return _bounded(row, where)


def change_source_ref(policy: JsonObject) -> JsonObject:
    checked = validate_change_source_policy(policy)
    return {
        "source_id": checked["source_id"],
        "policy_sha256": e.change_sha256(checked),
        "repository_id": checked["repository_id"],
        "commit_sha": checked["commit_sha"],
    }


def validate_change_sources_input(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"cursor", "limit"}, where)
    cursor = row["cursor"]
    _require(
        cursor is None
        or isinstance(cursor, str)
        and re.fullmatch(r"cs(?:0|[1-9][0-9]{0,2})", cursor) is not None
        and int(cursor[2:]) < SOURCES_MAX_ENTRIES,
        where,
        "invalid source cursor",
    )
    _require(
        type(row["limit"]) is int and 1 <= cast(int, row["limit"]) <= SOURCES_PAGE_SIZE,
        where,
        "limit1..32 required",
    )
    return _bounded(row, where)


def validate_change_sources_output(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"items", "next_cursor"}, where)
    _require(
        isinstance(row["items"], list) and len(row["items"]) <= SOURCES_PAGE_SIZE,
        where,
        "source page limit",
    )
    ids: list[str] = []
    for index, raw in enumerate(cast(list[JsonObject], row["items"])):
        item = _object(
            raw,
            {
                "source_ref",
                "project_id",
                "write_roots",
                "review_roots",
                "checks_profile_id",
                "execution_profile_id",
                "check_ids",
            },
            f"{where}.items[{index}]",
        )
        ref = validate_change_source_ref(item["source_ref"], where + ".source_ref")
        ids.append(cast(str, ref["source_id"]))
        if item["project_id"] is not None:
            _id(item["project_id"], where + ".project_id")
        for name in ("write_roots", "review_roots"):
            _paths(item[name], where + "." + name)
        for name in ("checks_profile_id", "execution_profile_id"):
            _name(item[name], where + "." + name)
        checks = item["check_ids"]
        _require(
            isinstance(checks, list) and 1 <= len(checks) <= 64,
            where,
            "1..64 check IDs required",
        )
        names = [
            _name(check, where + ".check_ids") for check in cast(list[object], checks)
        ]
        _require(
            names == sorted(set(names)), where, "check IDs must be unique and sorted"
        )
    _require(ids == sorted(set(ids)), where, "sources must be unique and sorted")
    validate_change_sources_input(
        {"cursor": row["next_cursor"], "limit": SOURCES_PAGE_SIZE}, where
    )
    _require(
        row["next_cursor"] is None or bool(row["items"]),
        where,
        "empty source page has no continuation",
    )
    return _bounded(row, where)


def validate_change_route_ref(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"provider_instance_id", "route_id", "sha256"}, where)
    _id(row["provider_instance_id"], where + ".provider_instance_id")
    _name(row["route_id"], where + ".route_id")
    _sha(row["sha256"], where + ".sha256")
    return _bounded(row, where)


def validate_change_proposal_ref(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"provider_instance_id", "proposal_id", "sha256"}, where)
    _id(row["provider_instance_id"], where + ".provider_instance_id")
    _id(row["proposal_id"], where + ".proposal_id")
    _sha(row["sha256"], where + ".sha256")
    return _bounded(row, where)


def validate_change_route_origin(value: object, where: str = "value") -> JsonObject:
    if isinstance(value, dict) and value.get("kind") == "workspace_command":
        row = _object(
            value,
            {"kind", "request_id", "expected_resource_revision", "proposal_ref"},
            where,
        )
        _text(row["request_id"], where + ".request_id", 128)
        validate_workspace_revision(
            row["expected_resource_revision"], where + ".expected_resource_revision"
        )
        validate_change_proposal_ref(row["proposal_ref"], where + ".proposal_ref")
        return _bounded(row, where)
    return _bounded(validate_conversation_origin(value, where), where)


def validate_change_route(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {
            "route_id",
            "key",
            "execution_input_sha256",
            "source_ref",
            "origin",
            "assistant_return",
            "result_target",
            "authority",
            "project_snapshot",
        },
        where,
    )
    _name(row["route_id"], where + ".route_id")
    _key(row["key"], where + ".key")
    _sha(row["execution_input_sha256"], where + ".execution_input_sha256")
    validate_change_source_ref(row["source_ref"], where + ".source_ref")
    origin = validate_change_route_origin(row["origin"], where + ".origin")
    target = _object(
        row["assistant_return"],
        {"conversation_ref", "reply_to"},
        where + ".assistant_return",
    )
    conversation = validate_conversation_ref(
        target["conversation_ref"], where + ".assistant_return.conversation_ref"
    )
    validate_target(target["reply_to"], where + ".assistant_return.reply_to")
    result_target = _object(
        row["result_target"],
        {"kind", "provider_instance_id", "task_id", "conversation_ref"},
        where + ".result_target",
    )
    _require(
        result_target["kind"] == "workspace_task",
        where,
        "workspace task target required",
    )
    _id(
        result_target["provider_instance_id"],
        where + ".result_target.provider_instance_id",
    )
    _id(result_target["task_id"], where + ".result_target.task_id")
    validate_conversation_ref(
        result_target["conversation_ref"], where + ".result_target.conversation_ref"
    )
    authority = validate_change_authority(row["authority"], where + ".authority")
    scope = cast(JsonObject, authority["scope"])
    _require(
        result_target["conversation_ref"] == conversation
        and conversation["provider_instance_id"]
        == scope["assistant_provider_instance_id"]
        and result_target["provider_instance_id"] == scope["issuer_instance_id"],
        where,
        "recipient/issuer authority mismatch",
    )
    if origin["kind"] == "conversation":
        _require(
            origin["conversation_ref"] == conversation
            and origin["reply_to"] == target["reply_to"],
            where,
            "origin/return mismatch",
        )
    else:
        _require(
            cast(JsonObject, origin["proposal_ref"])["provider_instance_id"]
            == result_target["provider_instance_id"],
            where,
            "foreign proposal provider",
        )
    if row["project_snapshot"] is not None:
        project = _object(
            row["project_snapshot"],
            {"project", "resource_revision"},
            where + ".project_snapshot",
        )
        validate_workspace_project(
            project["project"], where + ".project_snapshot.project"
        )
        validate_workspace_revision(
            project["resource_revision"], where + ".project_snapshot.resource_revision"
        )
    return _bounded(row, where)


def parse_change_owned_json(
    raw: object,
    expected_sha256: object,
    validator: Callable[[object, str], JsonObject],
    where: str,
    maximum: int = INGRESS_MAX_BYTES,
) -> JsonObject:
    _require(isinstance(raw, str), where, "raw JSON string required")
    try:
        encoded = cast(str, raw).encode("utf-8")
    except UnicodeError as exc:
        raise ConfigError(f"{where}: invalid UTF8") from exc
    _require(len(encoded) <= maximum, where, "raw JSON byte limit")
    _require(
        hashlib.sha256(encoded).hexdigest() == _sha(expected_sha256, where + ".sha256"),
        where,
        "raw JSON hash mismatch",
    )
    return validator(e.parse_change_json(encoded), where)


def validate_change_route_read_input(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"route_ref"}, where)
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    return _bounded(row, where)


def validate_change_route_read_output(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(value, {"route_ref", "route_json"}, where)
    ref = validate_change_route_ref(row["route_ref"], where + ".route_ref")
    route = parse_change_owned_json(
        row["route_json"], ref["sha256"], validate_change_route, where + ".route_json"
    )
    _require(
        route["route_id"] == ref["route_id"]
        and cast(JsonObject, route["result_target"])["provider_instance_id"]
        == ref["provider_instance_id"],
        where,
        "route ref/body mismatch",
    )
    return _bounded(row, where, INGRESS_MAX_BYTES * 2)


def validate_change_ingress(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"execution_input", "source_ref", "route_ref"}, where)
    execution = c.validate_accept_input(
        row["execution_input"], where + ".execution_input"
    )
    source = validate_change_source_ref(row["source_ref"], where + ".source_ref")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    refs = cast(
        JsonObject, cast(JsonObject, execution["snapshot"])["context_snapshot"]
    )["resource_refs"]
    _require(
        refs
        == [
            {
                "uri": "repo://" + cast(str, source["repository_id"]),
                "revision": source["commit_sha"],
            }
        ],
        where,
        "execution/source mismatch",
    )
    _bounded(row, where)
    cancellation = {
        "request_id": "\0" * 128,
        "key": execution["key"],
        "ingress_sha256": e.change_sha256(row),
        "route_ref": row["route_ref"],
        "execution_input": execution,
    }
    _bounded(cancellation, where + ".cancel_budget")
    return row


def validate_change_ingress_receipt(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"key", "ingress_sha256", "admission", "route_ref"}, where)
    key = _key(row["key"], where + ".key")
    _sha(row["ingress_sha256"], where + ".ingress_sha256")
    admission = c.validate_admission(row["admission"], where + ".admission")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    _require(admission["key"] == key, where, "admission key mismatch")
    return _bounded(row, where)


def validate_change_ingress_cancel_input(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(
        value,
        {"request_id", "key", "ingress_sha256", "route_ref", "execution_input"},
        where,
    )
    _text(row["request_id"], where + ".request_id", 128)
    key = _key(row["key"], where + ".key")
    _sha(row["ingress_sha256"], where + ".ingress_sha256")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    execution = c.validate_accept_input(
        row["execution_input"], where + ".execution_input"
    )
    _require(execution["key"] == key, where, "cancellation/input key mismatch")
    return _bounded(row, where)


def validate_change_ingress_cancel_receipt(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(
        value, {"request_id", "key", "ingress_sha256", "status", "admission"}, where
    )
    _text(row["request_id"], where + ".request_id", 128)
    key = _key(row["key"], where + ".key")
    _sha(row["ingress_sha256"], where + ".ingress_sha256")
    if row["status"] == "closed_before_admission":
        _require(
            row["admission"] is None, where, "closed receipt cannot contain admission"
        )
    else:
        _require(row["status"] == "admitted", where, "unknown cancellation status")
        admission = c.validate_admission(row["admission"], where + ".admission")
        _require(admission["key"] == key, where, "admission key mismatch")
    return _bounded(row, where)


def validate_change_ingress_lookup_output(
    value: object, where: str = "value"
) -> JsonObject:
    _require(isinstance(value, dict), where, "object required")
    if cast(dict, value).get("status") == "not_found":
        return _object(value, {"status"}, where)
    row = _object(value, {"status", "receipt"}, where)
    if row["status"] == "found":
        validate_change_ingress_receipt(row["receipt"], where + ".receipt")
    else:
        _require(row["status"] == "closed", where, "unknown lookup status")
        receipt = validate_change_ingress_cancel_receipt(
            row["receipt"], where + ".receipt"
        )
        _require(
            receipt["status"] == "closed_before_admission",
            where,
            "closed lookup requires tombstone",
        )
    return _bounded(row, where)


def validate_change_ingress_read_output(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(
        value,
        {
            "ingress",
            "receipt",
            "source_policy_json",
            "checks_profile",
            "execution_profile",
        },
        where,
    )
    ingress = validate_change_ingress(row["ingress"], where + ".ingress")
    receipt = validate_change_ingress_receipt(row["receipt"], where + ".receipt")
    source = cast(JsonObject, ingress["source_ref"])
    policy = parse_change_owned_json(
        row["source_policy_json"],
        source["policy_sha256"],
        validate_change_source_policy,
        where + ".source_policy_json",
    )
    _require(
        change_source_ref(policy) == source
        and receipt["route_ref"] == ingress["route_ref"]
        and receipt["ingress_sha256"] == e.change_sha256(ingress),
        where,
        "ingress ref/hash mismatch",
    )
    execution = cast(JsonObject, ingress["execution_input"])
    admission = cast(JsonObject, receipt["admission"])
    _require(
        receipt["key"] == execution["key"]
        and admission["intent_sha256"] == e.change_sha256(execution),
        where,
        "execution input hash mismatch",
    )
    for name, validator in (
        ("checks_profile", e.validate_checks_profile_bundle),
        ("execution_profile", e.validate_execution_profile_bundle),
    ):
        bundle = validator(row[name], where + "." + name)
        _require(bundle["ref"] == policy[name], where, "frozen profile mismatch")
    return _bounded(row, where, 1048576)
