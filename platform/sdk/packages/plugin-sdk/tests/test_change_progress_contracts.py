"""Bounded progress, immutable outcome correlation and derived cancel headroom."""

from __future__ import annotations

import json
from copy import deepcopy
from importlib.resources import files

import pytest
from serafima_plugin_api import ConfigError

from serafima_plugin_sdk.contracts import change as c
from serafima_plugin_sdk.contracts import change_execution as e
from serafima_plugin_sdk.contracts import change_ingress as i
from serafima_plugin_sdk.contracts import change_outcome as o
from serafima_plugin_sdk.contracts.change_progress import (
    change_progress_view,
    validate_change_progress_view,
)

CORPUS = json.loads(
    files("serafima_plugin_sdk")
    .joinpath("resources/change_ingress/vectors.json")
    .read_text()
)
BASE = CORPUS["positive"]
OLD = json.loads(
    files("serafima_plugin_sdk")
    .joinpath("resources/code_change/vectors.json")
    .read_text()
)


def old(name):
    return deepcopy(
        next(row["value"] for row in OLD if row["valid"] and row["contract"] == name)
    )


def dense_ingress():
    value = deepcopy(BASE["ingress"])
    execution = value["execution_input"]
    execution["snapshot"]["goal"] = "🧪" * 8000
    execution["snapshot"]["context_snapshot"]["context_text"] = "🧪" * 16000
    execution["task"]["criteria"] = [
        {
            "id": "criterion" + str(index),
            "description": "🧪" * 2000,
            "check_ids": ["unit"],
        }
        for index in range(16)
    ]
    execution["task"]["guarantees"] = [
        {
            "id": "guarantee" + str(index),
            "description": "🧪" * 2000,
            "check_ids": ["unit"],
        }
        for index in range(4)
    ]
    execution["task"]["guarantees"].append(
        {"id": "extra", "description": "🧪" * 600, "check_ids": ["unit"]}
    )
    return value


def cancellation(ingress, request_id):
    return {
        "request_id": request_id,
        "key": ingress["execution_input"]["key"],
        "ingress_sha256": e.change_sha256(ingress),
        "route_ref": ingress["route_ref"],
        "execution_input": ingress["execution_input"],
    }


@pytest.mark.parametrize("request_id", ["x" * 32, "x" * 64, "x" * 128, "\0" * 128])
def test_fresh_ingress_refuses_cancel_overflow_before_an_uncancellable_intent(
    request_id,
):
    value = dense_ingress()
    entry = value["execution_input"]["task"]["guarantees"][-1]
    remaining = (
        i.INGRESS_MAX_BYTES
        + 1
        - len(e.canonical_change_bytes(cancellation(value, request_id)))
    )
    assert remaining > 0
    entry["description"] += "a" * remaining
    assert len(e.canonical_change_bytes(value)) <= i.INGRESS_MAX_BYTES
    c.validate_accept_input(value["execution_input"])
    assert (
        len(e.canonical_change_bytes(cancellation(value, request_id)))
        == i.INGRESS_MAX_BYTES + 1
    )
    with pytest.raises(ConfigError, match="cancel_budget"):
        i.validate_change_ingress(value)
    with pytest.raises(ConfigError):
        i.validate_change_ingress_cancel_input(cancellation(value, request_id))


def test_exact_worst_request_id_cancel_boundary_keeps_frozen_input_unchanged():
    value = dense_ingress()
    value["execution_input"]["task"]["guarantees"][-1]["description"] += "a" * (
        i.INGRESS_MAX_BYTES
        - len(e.canonical_change_bytes(cancellation(value, "\0" * 128)))
    )
    before = deepcopy(value["execution_input"])
    assert i.validate_change_ingress(value) == value
    for request_id in ("x" * 32, "x" * 64, "x" * 128, "\0" * 128):
        i.validate_change_ingress_cancel_input(cancellation(value, request_id))
    assert value["execution_input"] == before


def test_progress_projects_valid_megabyte_view_without_exposing_execution_bodies():
    view = old("work_view")
    view["plan"] = old("plan")
    view["plan_sha256"] = e.change_sha256(view["plan"])
    task = dense_ingress()["execution_input"]["task"]
    spec = old("job_spec")
    spec.update(
        kind="edit",
        input={
            "source_input": {"source": view["plan"]["source"], "candidate": None},
            "checks_profile_ref": view["plan"]["checks_profile"]["ref"],
            "execution_profile_ref": view["plan"]["execution_profile"]["ref"],
            "goal": "🧪" * 8000,
            "context_text": "🧪" * 16000,
            "task": task,
            "feedback": None,
        },
    )
    view["stages"] = []
    for index in range(5):
        current = {**deepcopy(spec), "stage_id": "stage" + str(index)}
        view["stages"].append(
            {
                "stage_id": current["stage_id"],
                "step": "edit",
                "round_id": None,
                "spec": current,
                "spec_sha256": e.change_sha256(current),
                "job_ref": None,
                "snapshot": None,
            }
        )
    c.validate_work_view(view)
    assert len(e.canonical_change_bytes(view)) > 1048576
    projected = change_progress_view(view)
    assert len(e.canonical_change_bytes(projected)) < 131072
    assert "plan" not in projected and all(
        set(stage) == {"stage_ref", "step", "round_id", "state"}
        for stage in projected["stages"]
    )
    projected["stages"][0]["stage_ref"]["work_ref"] = {
        **projected["work_ref"],
        "work_id": "foreign",
    }
    with pytest.raises(ConfigError):
        validate_change_progress_view(projected)


@pytest.mark.parametrize(
    "field,value",
    [
        ("route_ref", {**BASE["route_ref"], "sha256": "f" * 64}),
        ("ingress_sha256", "f" * 64),
        ("execution_input_sha256", "f" * 64),
    ],
)
def test_hash_correct_outcome_from_other_immutable_ingress_refuses(field, value):
    record = deepcopy(BASE["ingress_read_output"])
    wrapper = deepcopy(BASE["outcome_read_output"])
    assert o.correlate_change_outcome_ingress(record, wrapper)
    body = json.loads(wrapper["outcome_json"])
    body[field] = value
    wrapper["outcome_json"] = e.canonical_change_bytes(body).decode()
    wrapper["outcome_ref"]["sha256"] = e.change_sha256(body)
    o.validate_change_outcome_read_output(wrapper)
    with pytest.raises(ConfigError, match="immutable ingress"):
        o.correlate_change_outcome_ingress(record, wrapper)
