from __future__ import annotations

import hashlib
from typing import cast

from serafima_plugin_api import (
    CompositionSnapshot,
    ConfigError,
    Contribution,
    JsonObject,
    JsonValue,
    PackageIdentity,
    ServiceRef,
    canonical_json,
)

from domain.runtime.profile import PROFILE_VERSION, Profile
from domain.runtime.instance import LoadedInstance


def compute_revision(profile: Profile, instances: list[LoadedInstance]) -> str:
    material: JsonObject = {
        "profile": {
            "profile_version": PROFILE_VERSION,
            "plugins": [
                {
                    "id": spec.id,
                    "distribution": spec.distribution,
                    "factory": spec.factory,
                    "config": spec.config,
                    "bindings": cast(JsonObject, spec.bindings),
                }
                for spec in profile.plugins
            ],
        },
        "packages": [_identity_json(instance.artifact) for instance in instances],
        "contributions": [
            [
                _contribution_json(contribution, services=None)
                for contribution in instance.contributions
            ]
            for instance in instances
        ],
    }
    if profile.failure_areas is not None:
        cast(JsonObject, material["profile"])[
            "failure_areas"
        ] = profile.failure_areas.to_json()
    return hashlib.sha256(canonical_json(material).encode("utf-8")).hexdigest()


def build_snapshot(
    host_epoch: str, revision: str, instances: list[LoadedInstance]
) -> CompositionSnapshot:
    instance_json: list[JsonObject] = []
    for instance in instances:
        services = {
            contract: _service_json(
                ServiceRef(
                    instance_id=instance.instance_id,
                    contract=contract,
                    host_epoch=host_epoch,
                    catalog_revision=revision,
                )
            )
            for contract in instance.provides
        }
        contributions = [
            _contribution_json(
                contribution,
                services={
                    contract: services[contract]
                    for contract in contribution.service_contracts
                },
            )
            for contribution in instance.contributions
        ]
        instance_json.append(
            {
                "instance_id": instance.instance_id,
                "plugin_id": instance.plugin_id,
                "factory": instance.factory,
                "artifact": _identity_json(instance.artifact),
                "provides": cast(JsonValue, sorted(instance.provides)),
                "requires": dict(instance.requires),
                "bindings": dict(instance.bindings),
                "contributions": cast(JsonValue, contributions),
            }
        )
    try:
        return CompositionSnapshot(host_epoch, revision, instance_json)
    except ValueError as exc:
        raise ConfigError(f"snapshot не собран: {exc}") from exc


def _identity_json(identity: PackageIdentity) -> JsonObject:
    return {
        "distribution": identity.distribution,
        "version": identity.version,
        "root_package": identity.root_package,
        "source_kind": identity.source_kind,
        "code_sha256": identity.code_sha256,
        "wheel_sha256": identity.wheel_sha256,
    }


def _service_json(ref: ServiceRef) -> JsonObject:
    return {
        "instance_id": ref.instance_id,
        "contract": ref.contract,
        "host_epoch": ref.host_epoch,
        "catalog_revision": ref.catalog_revision,
    }


def _contribution_json(
    contribution: Contribution, services: dict[str, JsonObject] | None
) -> JsonObject:
    data: JsonObject = {
        "local_id": contribution.local_id,
        "kind": contribution.kind,
        "contract_version": contribution.contract_version,
        "payload": contribution.payload,
        "resources": [
            {
                "package": resource.package,
                "path": resource.path,
                "media_type": resource.media_type,
                "sha256": resource.sha256,
            }
            for resource in contribution.resources
        ],
        "service_contracts": list(contribution.service_contracts),
    }
    if services is not None:
        data["services"] = cast(JsonObject, services)
    return data
