from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api import Contribution, Handler, PackageIdentity, Plugin


@dataclass(frozen=True)
class LoadedInstance:
    instance_id: str
    plugin_id: str
    factory: str
    artifact: PackageIdentity
    plugin: Plugin
    provides: dict[str, Handler]
    requires: dict[str, str]
    bindings: dict[str, str]
    contributions: tuple[Contribution, ...]
