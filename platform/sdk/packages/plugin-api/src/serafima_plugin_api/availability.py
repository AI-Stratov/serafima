"""Immutable runtime availability observations."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from typing import cast

from .context import JsonObject, canonical_json, json_copy

_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
_STATUSES = {"starting", "available", "unavailable"}
_CLEANUP = {"not_required", "pending", "complete", "failed"}
_CAUSES = {
    "startup_failed",
    "worker_failed",
    "worker_ended",
    "worker_cancelled",
    "cleanup_failed",
}


def _object(value: object, keys: set[str], where: str) -> JsonObject:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError(f"{where}: неверные поля")
    return cast(JsonObject, value)


def _id(value: object, where: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError(f"{where}: неверный id")
    return value


def _observation(value: object, keys: set[str], where: str) -> JsonObject:
    row = _object(value, keys | {"status", "cleanup", "cause"}, where)
    if (
        not isinstance(row["status"], str)
        or row["status"] not in _STATUSES
        or not isinstance(row["cleanup"], str)
        or row["cleanup"] not in _CLEANUP
    ):
        raise ValueError(f"{where}: неизвестное состояние")
    if row["status"] != "unavailable":
        if row["cleanup"] != "not_required" or row["cause"] is not None:
            raise ValueError(f"{where}: доступное состояние содержит ошибку")
    else:
        if row["cleanup"] == "not_required":
            raise ValueError(f"{where}: не определено завершение очистки")
        if row["cause"] is not None:
            cause = _object(row["cause"], {"code", "instance_id"}, where + ".cause")
            if not isinstance(cause["code"], str) or cause["code"] not in _CAUSES:
                raise ValueError(f"{where}: неизвестная причина")
            _id(cause["instance_id"], where + ".cause.instance_id")
    return row


def validate_availability_snapshot(
    value: object, where: str = "availability"
) -> JsonObject:
    output = _object(
        value,
        {
            "host_epoch",
            "resource_revision",
            "primary_area_id",
            "ready",
            "areas",
            "instances",
        },
        where,
    )
    epoch = output["host_epoch"]
    try:
        parsed = uuid.UUID(cast(str, epoch))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{where}.host_epoch: неверный UUID") from exc
    if str(parsed) != epoch or parsed.version != 4:
        raise ValueError(f"{where}.host_epoch: требуется canonical UUIDv4")
    revision = output["resource_revision"]
    if (
        not isinstance(revision, str)
        or re.fullmatch(r"ra[1-9][0-9]{0,18}", revision) is None
        or int(revision[2:]) > 2**63 - 1
    ):
        raise ValueError(f"{where}.resource_revision: требуется revision raN")
    if type(output["ready"]) is not bool:
        raise ValueError(f"{where}.ready: требуется boolean")
    areas = output["areas"]
    instances = output["instances"]
    if not isinstance(areas, list) or not 1 <= len(areas) <= 64:
        raise ValueError(f"{where}.areas: неверный список областей")
    if not isinstance(instances, list) or len(instances) > 4096:
        raise ValueError(f"{where}.instances: неверный список экземпляров")
    by_area: dict[str, JsonObject] = {}
    for index, raw in enumerate(areas):
        row = _observation(raw, {"area_id"}, f"{where}.areas[{index}]")
        area_id = _id(row["area_id"], where + ".area_id")
        if area_id in by_area:
            raise ValueError(f"{where}: область повторяется")
        by_area[area_id] = row
    primary = _id(output["primary_area_id"], where + ".primary_area_id")
    if primary not in by_area or (
        output["ready"] and by_area[primary]["status"] != "available"
    ):
        raise ValueError(f"{where}: основная область не готова")
    by_instance: dict[str, JsonObject] = {}
    for index, raw in enumerate(instances):
        row = _observation(
            raw, {"instance_id", "area_id"}, f"{where}.instances[{index}]"
        )
        instance_id = _id(row["instance_id"], where + ".instance_id")
        area_id = _id(row["area_id"], where + ".area_id")
        if instance_id in by_instance or area_id not in by_area:
            raise ValueError(f"{where}: повтор или неизвестная область экземпляра")
        if (
            by_area[area_id]["status"] == "unavailable"
            and row["status"] != "unavailable"
        ):
            raise ValueError(f"{where}: экземпляр отключённой области доступен")
        by_instance[instance_id] = row
    for row in [*by_area.values(), *by_instance.values()]:
        cause = row["cause"]
        if cause is not None:
            causal = by_instance.get(cast(str, cast(JsonObject, cause)["instance_id"]))
            if causal is None or causal["area_id"] != row["area_id"]:
                raise ValueError(f"{where}: причина относится к другой области")
    return json_copy(output)


@dataclass(frozen=True, init=False)
class AvailabilitySnapshot:
    host_epoch: str
    resource_revision: str
    primary_area_id: str
    ready: bool
    _canonical: str

    def __init__(self, value: JsonObject) -> None:
        checked = validate_availability_snapshot(value)
        for name in ("host_epoch", "resource_revision", "primary_area_id", "ready"):
            object.__setattr__(self, name, checked[name])
        object.__setattr__(self, "_canonical", canonical_json(checked))

    @classmethod
    def from_json(cls, value: object) -> AvailabilitySnapshot:
        return cls(validate_availability_snapshot(value))

    def to_json(self) -> JsonObject:
        return json.loads(self._canonical)
