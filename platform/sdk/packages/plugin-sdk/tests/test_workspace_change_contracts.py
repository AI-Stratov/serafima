"""Tagged Workspace protocol, result and explicit command boundaries."""

from __future__ import annotations

import copy
import importlib.resources
import json

import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_sdk.contracts import workspace as w
from serafima_plugin_sdk.contracts import workspace_change as c
from serafima_plugin_sdk.contracts.change_progress import change_progress_view

BASE = json.loads(
    importlib.resources.files("serafima_plugin_sdk")
    .joinpath("resources/change_ingress/vectors.json")
    .read_text()
)["positive"]


def task():
    return {
        "task_id": "task-1",
        "title": "Правка",
        "goal": "Исправить границу",
        "project_id": None,
        "state": "open",
        "archived": False,
        "deferred_until": None,
        "seen_result_ref": None,
    }


def change_run():
    return {
        "protocol": "change.v2",
        "key": BASE["ingress_receipt"]["key"],
        "route_ref": BASE["route_ref"],
        "source_ref": BASE["source_ref"],
        "execution_input_sha256": BASE["route"]["execution_input_sha256"],
        "observed_at": "2026-11-16T00:00:00Z",
        "work_ref": BASE["outcome_ref"]["work_ref"],
        "status": "known",
        "delivery_state": "confirmed",
        "view": change_progress_view(
            json.loads(
                importlib.resources.files("serafima_plugin_sdk")
                .joinpath("resources/change_ingress/vectors.json")
                .read_text()
            )["support"]["work_view"]
        ),
        "error": None,
        "outcome_ref": BASE["outcome_ref"],
        "outcome_complete": True,
    }


def report_run():
    key = {"issuer_instance_id": "tools_report", "launch_id": "a" * 64}
    ref = {"provider_instance_id": "report_work", "work_id": "work-1"}
    return {
        "protocol": "report.v1",
        "key": key,
        "context_snapshot": {
            "project_ref": None,
            "project_resource_revision": None,
            "context_text": "",
            "resource_refs": [],
        },
        "observed_at": "2026-11-16T00:00:00Z",
        "work_ref": ref,
        "status": "known",
        "view": {
            "work_ref": ref,
            "admission": {"key": key, "work_ref": ref, "intent_sha256": "b" * 64},
            "phase": "active",
            "resource_revision": "w1",
            "cancel_requested": False,
            "reason": None,
            "accepted_result_ref": None,
            "uncertain": False,
        },
        "error": None,
    }


@pytest.mark.parametrize("factory", [change_run, report_run])
def test_tagged_run_keeps_its_own_validator(factory):
    value = copy.deepcopy(factory())
    assert c.validate_workspace_run_v2(value) == value
    if value["protocol"] == "change.v2":
        with pytest.raises(ConfigError):
            w.validate_workspace_run(value, "run")
    else:
        assert w.validate_workspace_run(
            {k: v for k, v in value.items() if k != "protocol"}, "run"
        )
    value["protocol"] = "arbitrary-json"
    with pytest.raises(ConfigError):
        c.validate_workspace_run_v2(value)


@pytest.mark.parametrize("status", ["pending", "closed", "unavailable"])
def test_unresolved_status_never_claims_a_live_work_view(status):
    value = copy.deepcopy(change_run())
    value.update(
        status=status,
        view=None,
        outcome_complete=status == "closed",
        delivery_state=(
            "closed"
            if status == "closed"
            else "unknown" if status == "pending" else "confirmed"
        ),
    )
    if status == "unavailable":
        value["error"] = {"code": "unavailable", "message": "Owner unavailable"}
    else:
        value.update(work_ref=None, outcome_ref=None)
    assert c.validate_workspace_run_v2(value) == value
    value["view"] = json.loads(
        importlib.resources.files("serafima_plugin_sdk")
        .joinpath("resources/change_ingress/vectors.json")
        .read_text()
    )["support"]["work_view"]
    with pytest.raises(ConfigError):
        c.validate_workspace_run_v2(value)


def test_known_terminal_without_complete_outcome_is_explicit_catchup():
    value = copy.deepcopy(change_run())
    value.update(outcome_ref=None, outcome_complete=False)
    assert c.validate_workspace_run_v2(value) == value
    value["outcome_complete"] = True
    with pytest.raises(ConfigError):
        c.validate_workspace_run_v2(value)


@pytest.mark.parametrize("field", ["seen_result_ref", "task_id", "goal", "state"])
def test_task_required_fields_remain_closed(field):
    value = task()
    value.pop(field)
    with pytest.raises(ConfigError):
        c.validate_workspace_task_v2(value)


def test_seen_ref_is_typed_and_cannot_collide_by_string_id():
    value = task()
    value["seen_result_ref"] = {"protocol": "change.v2", "ref": BASE["outcome_ref"]}
    assert c.validate_workspace_task_v2(value) == value
    value["seen_result_ref"]["protocol"] = "report.v1"
    with pytest.raises(ConfigError):
        c.validate_workspace_task_v2(value)


def test_both_run_protocols_fit_same_task_without_erasing_old_report_contract():
    value = {
        "resource_revision": "ws2",
        "task": task(),
        "conversations": [],
        "runs": [report_run(), change_run()],
        "next_cursor": None,
    }
    assert c.validate_workspace_task_output_v2(value) == value
    with pytest.raises(ConfigError):
        w.validate_workspace_task_output(value, "task")


def test_explicit_change_arguments_cannot_supply_target_or_approval():
    value = {
        "source_ref": BASE["source_ref"],
        "goal": BASE["ingress"]["execution_input"]["snapshot"]["goal"],
        "task": BASE["ingress"]["execution_input"]["task"],
        "relation": "new",
        "origin": BASE["route"]["origin"],
        "tool_call_id": "tool-call-1",
    }
    assert c.validate_workspace_change_launch_input(value) == value
    for field, forged in {
        "task_id": "other",
        "project_id": "other",
        "approved": True,
        "shell": "rm -rf /",
        "repository_path": "/tmp/private",
    }.items():
        with pytest.raises(ConfigError):
            c.validate_workspace_change_launch_input({**value, field: forged})


def test_managed_cancel_receipt_reports_requested_separately_from_cancelled():
    action = {
        "kind": "change_task_cancel",
        "task_id": "task-1",
        "key": BASE["ingress_receipt"]["key"],
    }
    value = {
        "request_id": "cancel-command",
        "command_id": "apply_v2",
        "input": {"action": action},
        "before_revision": "ws1",
        "resource_revision": "ws2",
        "changed": True,
        "result": {"task_id": "task-1", "status": "requested"},
    }
    assert c.validate_workspace_receipt_v2(value) == value
    value["result"]["status"] = "accepted"
    with pytest.raises(ConfigError):
        c.validate_workspace_receipt_v2(value)


def test_proposal_start_requires_immutable_ref_not_last_selected_task():
    value = {
        "request_id": "explicit-start",
        "expected_resource_revision": "ws2",
        "action": {
            "kind": "change_proposal_start",
            "proposal_ref": {
                "provider_instance_id": "workspace",
                "proposal_id": "proposal-1",
                "sha256": "c" * 64,
            },
        },
    }
    assert c.validate_workspace_apply_input_v2(value) == value
    value["action"]["task_id"] = "last-selected"
    with pytest.raises(ConfigError):
        c.validate_workspace_apply_input_v2(value)


def test_result_keeps_raw_hash_and_protocol_instead_of_fake_report():
    ref = {"protocol": "change.v2", "ref": BASE["outcome_ref"]}
    value = {"result_ref": ref, "value": BASE["outcome_read_output"]}
    assert c.validate_workspace_result_output_v2(value) == value
    value = copy.deepcopy(value)
    value["result_ref"]["protocol"] = "report.v1"
    with pytest.raises(ConfigError):
        c.validate_workspace_result_output_v2(value)


@pytest.mark.asyncio
async def test_retained_pending_launch_has_no_fabricated_work_receipt_and_checks_owner():
    from serafima_plugin_api import ServiceError
    from serafima_plugin_sdk.clients.workspace_change import WorkspaceChangeClient

    payload = {
        "source_ref": BASE["source_ref"],
        "goal": BASE["ingress"]["execution_input"]["snapshot"]["goal"],
        "task": BASE["ingress"]["execution_input"]["task"],
        "relation": "new",
        "origin": BASE["route"]["origin"],
        "tool_call_id": "runtime-call",
    }
    result = {
        "status": "pending",
        "task_id": "task-1",
        "key": {"issuer_instance_id": "workspace", "launch_id": "a" * 64},
        "route_ref": BASE["route_ref"],
    }

    async def caller(value, context):
        return copy.deepcopy(result)

    client = WorkspaceChangeClient(
        caller, expected_provider="workspace", expected_work_provider="change_work"
    )
    assert await client.launch(payload) == result
    with pytest.raises(ConfigError):
        c.validate_workspace_change_launch_output({**result, "receipt": None})
    result["route_ref"] = {**result["route_ref"], "provider_instance_id": "foreign"}
    with pytest.raises(ServiceError):
        await client.launch(payload)


def test_already_finished_cancel_is_bound_to_exact_work_revision():
    result = {
        "task_id": "task-1",
        "status": "already_finished",
        "work_ref": BASE["outcome_ref"]["work_ref"],
        "work_revision": "w42",
    }
    value = {
        "request_id": "cancel",
        "command_id": "apply_v2",
        "input": {
            "action": {
                "kind": "change_task_cancel",
                "task_id": "task-1",
                "key": BASE["ingress_receipt"]["key"],
            }
        },
        "before_revision": "ws2",
        "resource_revision": "ws2",
        "changed": False,
        "result": result,
    }
    assert c.validate_workspace_receipt_v2(value) == value
    for field in ("work_ref", "work_revision"):
        wrong = copy.deepcopy(value)
        wrong["result"].pop(field)
        with pytest.raises(ConfigError):
            c.validate_workspace_receipt_v2(wrong)
    value["result"]["work_revision"] = "w0"
    with pytest.raises(ConfigError):
        c.validate_workspace_receipt_v2(value)


@pytest.mark.parametrize("delivery", ["prepared", "dispatched", "unknown"])
def test_unconfirmed_run_exposes_delivery_stage_without_claiming_model_running(
    delivery,
):
    value = copy.deepcopy(change_run())
    value.update(
        status="pending",
        delivery_state=delivery,
        work_ref=None,
        view=None,
        outcome_ref=None,
        outcome_complete=False,
    )
    assert c.validate_workspace_run_v2(value) == value
    value["delivery_state"] = "confirmed"
    with pytest.raises(ConfigError):
        c.validate_workspace_run_v2(value)
