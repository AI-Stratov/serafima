from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import JsonObject

PROFILE_VERSION = 1


@dataclass(frozen=True)
class HostSettings:
    grace_seconds: float
    cancel_seconds: float
    close_seconds: float


@dataclass(frozen=True)
class PluginSpec:
    id: str
    distribution: str
    factory: str
    config: JsonObject
    bindings: dict[str, str]


@dataclass(frozen=True)
class FailureArea:
    area_id: str
    instance_ids: tuple[str, ...]
    critical_instance_ids: tuple[str, ...]

    def to_json(self) -> JsonObject:
        return {
            "area_id": self.area_id,
            "instance_ids": list(self.instance_ids),
            "critical_instance_ids": list(self.critical_instance_ids),
        }


@dataclass(frozen=True)
class FailureAreas:
    primary_area_id: str
    areas: tuple[FailureArea, ...]

    def to_json(self) -> JsonObject:
        return {
            "primary_area_id": self.primary_area_id,
            "areas": [area.to_json() for area in self.areas],
        }


@dataclass(frozen=True)
class Profile:
    host: HostSettings
    plugins: tuple[PluginSpec, ...]
    entry_plugin: str | None
    entry_contract: str | None
    failure_areas: FailureAreas | None = None

    def to_json(self) -> JsonObject:
        data: JsonObject = {
            "profile_version": PROFILE_VERSION,
            "host": {
                "grace_seconds": self.host.grace_seconds,
                "cancel_seconds": self.host.cancel_seconds,
                "close_seconds": self.host.close_seconds,
            },
            "plugins": [
                {
                    "id": spec.id,
                    "distribution": spec.distribution,
                    "factory": spec.factory,
                    "config": spec.config,
                    "bindings": cast(JsonObject, spec.bindings),
                }
                for spec in self.plugins
            ],
        }
        if self.entry_plugin is not None:
            data["entry_plugin"] = self.entry_plugin
            data["entry_contract"] = self.entry_contract
        if self.failure_areas is not None:
            data["failure_areas"] = self.failure_areas.to_json()
        return data
