from __future__ import annotations

import hashlib
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, canonical_json

from .delivery import validate_intent_sha256
from .execution import _object
from .work import (
    _goal,
    validate_assistant_return,
    validate_work_admission,
    validate_work_ref,
)
from .work_control import validate_work_error


def work_failure_id(work_ref: JsonObject) -> str:
    validate_work_ref(work_ref, "work_ref")
    return hashlib.sha256(
        canonical_json({"kind": "work_failure", "work_ref": work_ref}).encode("utf-8")
    ).hexdigest()


def work_failure_snapshot_sha256(snapshot: JsonObject) -> str:
    return hashlib.sha256(canonical_json(snapshot).encode("utf-8")).hexdigest()


def validate_work_failure_ref(value: object, where: str) -> JsonObject:
    ref = _object(value, {"work_ref", "failure_id", "sha256"}, where)
    work_ref = validate_work_ref(ref["work_ref"], f"{where}.work_ref")
    validate_intent_sha256(ref["failure_id"], f"{where}.failure_id")
    validate_intent_sha256(ref["sha256"], f"{where}.sha256")
    if ref["failure_id"] != work_failure_id(work_ref):
        raise ConfigError(f"{where}.failure_id не соответствует WorkRef")
    return ref


def validate_work_failure_read_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"failure_ref"}, where)
    validate_work_failure_ref(payload["failure_ref"], f"{where}.failure_ref")
    return payload


def validate_work_failure_read_output(value: object, where: str) -> JsonObject:
    output = _object(
        value,
        {"failure_ref", "admission", "goal", "phase", "reason", "assistant_return"},
        where,
    )
    ref = validate_work_failure_ref(output["failure_ref"], f"{where}.failure_ref")
    admission = validate_work_admission(output["admission"], f"{where}.admission")
    _goal(output["goal"], f"{where}.goal")
    if output["phase"] != "failed":
        raise ConfigError(f"{where}.phase должен быть failed")
    validate_work_error(output["reason"], f"{where}.reason")
    validate_assistant_return(output["assistant_return"], f"{where}.assistant_return")
    if admission["work_ref"] != ref["work_ref"]:
        raise ConfigError(f"{where}.admission другого work")
    snapshot: JsonObject = {
        key: item for key, item in output.items() if key != "failure_ref"
    }
    snapshot["work_ref"] = ref["work_ref"]
    if ref["sha256"] != work_failure_snapshot_sha256(snapshot):
        raise ConfigError(
            f"{where}.failure_ref.sha256 не соответствует frozen snapshot"
        )
    return cast(JsonObject, output)
