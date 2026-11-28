from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, cast

from .context import JsonObject, JsonValue, canonical_json

_ARTIFACT_KEYS = {
    "distribution",
    "version",
    "root_package",
    "source_kind",
    "code_sha256",
    "wheel_sha256",
}
_RESOURCE_KEYS = {"package", "path", "media_type", "sha256"}
_SERVICE_KEYS = {"instance_id", "contract", "host_epoch", "catalog_revision"}
_CONTRIBUTION_KEYS = {
    "local_id",
    "kind",
    "contract_version",
    "payload",
    "resources",
    "service_contracts",
    "services",
}
_INSTANCE_KEYS = {
    "instance_id",
    "plugin_id",
    "factory",
    "artifact",
    "provides",
    "requires",
    "bindings",
    "contributions",
}


def _exact_keys(value: object, keys: set[str], what: str) -> JsonObject:
    if not isinstance(value, dict) or set(value.keys()) != keys:
        raise ValueError(f"{what}: ключи должны быть ровно {sorted(keys)}")
    return value


def _sorted_provides(raw: object) -> list[JsonValue]:
    if isinstance(raw, dict):
        names = list(raw.keys())
    elif isinstance(raw, list):
        names = list(raw)
    else:
        raise ValueError("instance.provides: ожидается список или объект")
    if not all(isinstance(name, str) for name in names):
        raise ValueError("instance.provides: имена контрактов должны быть строками")
    return cast("list[JsonValue]", sorted(names))


def _normalise_instance(raw: object) -> JsonObject:
    instance = _exact_keys(raw, _INSTANCE_KEYS, "instance")
    artifact = _exact_keys(instance["artifact"], _ARTIFACT_KEYS, "instance.artifact")
    requires = _checked_object(instance["requires"], "instance.requires")
    bindings = _checked_object(instance["bindings"], "instance.bindings")
    contributions = instance["contributions"]
    if not isinstance(contributions, list):
        raise ValueError("instance.contributions: ожидается список")
    normalised: list[JsonObject] = []
    for entry in contributions:
        contribution = _exact_keys(entry, _CONTRIBUTION_KEYS, "contribution")
        resources = contribution["resources"]
        if not isinstance(resources, list):
            raise ValueError("contribution.resources: ожидается список")
        for resource in resources:
            _exact_keys(resource, _RESOURCE_KEYS, "resource")
        services = _checked_object(contribution["services"], "contribution.services")
        for service in services.values():
            _exact_keys(service, _SERVICE_KEYS, "service")
        normalised.append(dict(contribution))
    return {
        "instance_id": instance["instance_id"],
        "plugin_id": instance["plugin_id"],
        "factory": instance["factory"],
        "artifact": dict(artifact),
        "provides": _sorted_provides(instance["provides"]),
        "requires": requires,
        "bindings": bindings,
        "contributions": cast("list[JsonValue]", normalised),
    }


def _checked_object(value: object, what: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError(f"{what}: ожидается объект")
    return value


@dataclass(frozen=True, init=False)
class CompositionSnapshot:
    host_epoch: str
    revision: str
    _canonical: str

    def __init__(
        self, host_epoch: str, revision: str, instances: Iterable[JsonObject]
    ) -> None:
        payload: JsonObject = {
            "host_epoch": host_epoch,
            "revision": revision,
            "instances": cast(
                "list[JsonValue]",
                [_normalise_instance(instance) for instance in instances],
            ),
        }
        object.__setattr__(self, "host_epoch", host_epoch)
        object.__setattr__(self, "revision", revision)
        object.__setattr__(self, "_canonical", canonical_json(payload))

    def to_json(self) -> JsonObject:
        return json.loads(self._canonical)
