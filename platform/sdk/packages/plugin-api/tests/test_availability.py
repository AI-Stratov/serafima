"""Immutable and closed runtime availability snapshots."""

import copy

import pytest

from serafima_plugin_api import AvailabilitySnapshot, validate_availability_snapshot


def value():
    cause = {"code": "worker_failed", "instance_id": "work"}
    return {
        "host_epoch": "11111111-1111-4111-8111-111111111111",
        "resource_revision": "ra2",
        "primary_area_id": "main",
        "ready": True,
        "areas": [
            {
                "area_id": "main",
                "status": "available",
                "cleanup": "not_required",
                "cause": None,
            },
            {
                "area_id": "works",
                "status": "unavailable",
                "cleanup": "pending",
                "cause": cause,
            },
        ],
        "instances": [
            {
                "instance_id": "assistant",
                "area_id": "main",
                "status": "available",
                "cleanup": "not_required",
                "cause": None,
            },
            {
                "instance_id": "work",
                "area_id": "works",
                "status": "unavailable",
                "cleanup": "pending",
                "cause": copy.deepcopy(cause),
            },
        ],
    }


def test_snapshot_copies_input_and_each_observation():
    original = value()
    snapshot = AvailabilitySnapshot.from_json(original)
    original["ready"] = False
    first = snapshot.to_json()
    first["instances"].clear()
    assert snapshot.to_json() == value()
    assert snapshot.ready is True
    assert snapshot.primary_area_id == "main"
    assert snapshot.resource_revision == "ra2"


@pytest.mark.parametrize(
    "change",
    [
        lambda x: x.update(ready=1),
        lambda x: x.update(host_epoch="foreign"),
        lambda x: x.update(resource_revision="ra0"),
        lambda x: x.update(resource_revision="ra9223372036854775808"),
        lambda x: x.update(primary_area_id="foreign"),
        lambda x: x["areas"].append(copy.deepcopy(x["areas"][0])),
        lambda x: x["instances"].append(copy.deepcopy(x["instances"][0])),
        lambda x: x["instances"][0].update(status=[]),
        lambda x: x["instances"][0].update(cleanup={}),
        lambda x: x["instances"][1].update(
            status="available", cleanup="not_required", cause=None
        ),
        lambda x: x["areas"][1]["cause"].update(instance_id="assistant"),
        lambda x: x["areas"][1]["cause"].update(code=[]),
        lambda x: x["areas"][1]["cause"].update(message="raw error"),
        lambda x: x["instances"][1].update(area_id="foreign"),
        lambda x: x["areas"][0].update(status="starting"),
        lambda x: x.update(incarnation="replacement"),
    ],
)
def test_refuses_invalid_or_foreign_availability(change):
    observation = value()
    change(observation)
    with pytest.raises(ValueError):
        validate_availability_snapshot(observation)


def test_optional_instance_failure_does_not_require_area_failure():
    observation = value()
    observation["areas"][1].update(
        status="available", cleanup="not_required", cause=None
    )
    assert AvailabilitySnapshot(observation).ready


def test_unknown_failure_owner_remains_null():
    observation = value()
    observation["areas"][1]["cause"] = None
    observation["instances"][1]["cause"] = None
    assert AvailabilitySnapshot(observation).to_json() == observation
