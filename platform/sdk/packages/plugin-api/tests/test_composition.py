import dataclasses
from typing import Any

import pytest

from serafima_plugin_api import CompositionSnapshot, canonical_json

INSTANCE: dict[str, Any] = {
    "instance_id": "formatter",
    "plugin_id": "serafima-example-formatter",
    "factory": "serafima_example_formatter.plugin:factory",
    "artifact": {
        "distribution": "serafima-example-formatter",
        "version": "0.1.0",
        "root_package": "serafima_example_formatter",
        "source_kind": "installed",
        "code_sha256": "ab" * 32,
        "wheel_sha256": None,
    },
    "provides": {"b.v0": {}, "a.v0": {}},
    "requires": {"dep": "other.v0"},
    "bindings": {"dep": "other"},
    "contributions": [
        {
            "local_id": "main",
            "kind": "setting",
            "contract_version": "0.1",
            "payload": {"key": "value"},
            "resources": [
                {
                    "package": "serafima-example-formatter",
                    "path": "assets/x.json",
                    "media_type": "application/json",
                    "sha256": "cd" * 32,
                }
            ],
            "service_contracts": ["a.v0"],
            "services": {
                "a.v0": {
                    "instance_id": "formatter",
                    "contract": "a.v0",
                    "host_epoch": "epoch",
                    "catalog_revision": "rev",
                }
            },
        }
    ],
}


def test_snapshot_shape_matches_contract() -> None:
    snapshot = CompositionSnapshot("epoch", "rev", [INSTANCE])
    data: dict[str, Any] = snapshot.to_json()
    assert set(data) == {"host_epoch", "revision", "instances"}
    assert data["host_epoch"] == "epoch"
    assert data["revision"] == "rev"
    instance = data["instances"][0]
    assert set(instance) == {
        "instance_id",
        "plugin_id",
        "factory",
        "artifact",
        "provides",
        "requires",
        "bindings",
        "contributions",
    }
    assert instance["provides"] == ["a.v0", "b.v0"]
    assert set(instance["artifact"]) == {
        "distribution",
        "version",
        "root_package",
        "source_kind",
        "code_sha256",
        "wheel_sha256",
    }
    contribution = instance["contributions"][0]
    assert set(contribution) == {
        "local_id",
        "kind",
        "contract_version",
        "payload",
        "resources",
        "service_contracts",
        "services",
    }
    assert set(contribution["resources"][0]) == {
        "package",
        "path",
        "media_type",
        "sha256",
    }
    assert set(contribution["services"]["a.v0"]) == {
        "instance_id",
        "contract",
        "host_epoch",
        "catalog_revision",
    }
    assert canonical_json(data) == canonical_json(data)


def test_snapshot_is_frozen() -> None:
    snapshot = CompositionSnapshot("epoch", "rev", [INSTANCE])
    with pytest.raises(dataclasses.FrozenInstanceError):
        snapshot.host_epoch = "other"  # type: ignore[misc]


def test_to_json_returns_independent_copies() -> None:
    snapshot = CompositionSnapshot("epoch", "rev", [INSTANCE])
    first: dict[str, Any] = snapshot.to_json()
    first["instances"][0]["provides"].append("zzz")
    first["instances"][0]["artifact"]["version"] = "9.9.9"
    first["instances"][0]["contributions"][0]["payload"]["key"] = "mutated"
    second: dict[str, Any] = snapshot.to_json()
    assert second["instances"][0]["provides"] == ["a.v0", "b.v0"]
    assert second["instances"][0]["artifact"]["version"] == "0.1.0"
    assert second["instances"][0]["contributions"][0]["payload"] == {"key": "value"}


@pytest.mark.parametrize(
    "broken",
    [
        {"instance_id": "x"},
        {**INSTANCE, "extra": 1},
        {**INSTANCE, "artifact": {"distribution": "d"}},
        {**INSTANCE, "contributions": [{"local_id": "x"}]},
        {
            **INSTANCE,
            "contributions": [
                {
                    **INSTANCE["contributions"][0],
                    "services": {"a.v0": {"instance_id": "i"}},
                }
            ],
        },
    ],
)
def test_snapshot_rejects_wrong_shapes(broken: dict) -> None:
    with pytest.raises(ValueError):
        CompositionSnapshot("epoch", "rev", [broken])
