from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from .context import JsonObject


@dataclass(frozen=True)
class ResourceRef:
    package: str
    path: str
    media_type: str
    sha256: str


@dataclass(frozen=True)
class ServiceRef:
    instance_id: str
    contract: str
    host_epoch: str
    catalog_revision: str


@dataclass(frozen=True)
class PackageIdentity:
    distribution: str
    version: str
    root_package: str
    source_kind: Literal["installed", "editable"]
    code_sha256: str
    wheel_sha256: str | None


class Contribution(Protocol):
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    resources: tuple[ResourceRef, ...]
    service_contracts: tuple[str, ...]

    def validate(self) -> None: ...
