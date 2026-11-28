"""Workspace wire rejects ambiguous scope and state before service calls."""

from copy import deepcopy

import pytest
from serafima_plugin_api import ConfigError

from serafima_plugin_sdk.contracts.workspace import (
    validate_workspace_action,
    validate_workspace_directory_output,
    validate_workspace_history_input,
    validate_workspace_launch_input,
    validate_workspace_run,
)


@pytest.mark.parametrize(
    "change",
    [{"task_id": "guessed"}, {"provider_instance_id": "foreign"}, {"mount": "private"}],
)
def test_model_launch_arguments_cannot_select_workspace_scope(change):
    origin = {
        "kind": "conversation",
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "main",
        },
        "turn_id": "turn-1",
        "reply_to": {"route": "text", "destination": "main"},
    }
    key = {"issuer_instance_id": "tools", "launch_id": "a" * 64}
    accept_input = {
        "key": key,
        "snapshot": {
            "launch_id": key["launch_id"],
            "origin": None,
            "goal": "Отчёт",
            "context_snapshot": {
                "project_ref": None,
                "project_resource_revision": None,
                "context_text": "",
                "resource_refs": [{"uri": "repo://repository", "revision": "a" * 40}],
            },
            "result_target": None,
        },
        "assistant_return": {
            "conversation_ref": origin["conversation_ref"],
            "reply_to": origin["reply_to"],
        },
    }
    payload = {
        "accept_input": accept_input,
        "admission": None,
        "relation": "continue",
        "origin": origin,
        "tool_call_id": "tool",
    }
    validate_workspace_launch_input(payload, "input")
    with pytest.raises(ConfigError):
        validate_workspace_launch_input({**payload, **change}, "input")


@pytest.mark.parametrize(
    "changes",
    [
        {"include_archived": 1},
        {"limit": True},
        {"limit": 51},
        {"query": "a" * 201},
        {"project_id": "x", "extra": True},
    ],
)
def test_history_rejects_unbounded_or_ambiguous_query(changes):
    payload = {
        "query": "",
        "project_id": None,
        "include_archived": False,
        "cursor": None,
        "limit": 20,
    }
    with pytest.raises(ConfigError):
        validate_workspace_history_input({**payload, **changes}, "input")


@pytest.mark.parametrize(
    "changes",
    [
        {"deferred_until": "2026-02-30"},
        {"deferred_until": "20261115"},
        {"state": "running"},
        {"archived": 1},
        {"task_id": None},
    ],
)
def test_task_metadata_rejects_execution_state_and_invalid_date(changes):
    action = {
        "kind": "task_update",
        "task_id": "task-1",
        "title": "Отчёт",
        "state": "done",
        "archived": False,
        "deferred_until": None,
    }
    with pytest.raises(ConfigError):
        validate_workspace_action({**action, **changes}, "input")


@pytest.mark.parametrize(
    "change", ["foreign", "duplicate", "missing_default", "extra_field"]
)
def test_directory_rejects_provider_scope_confusion(change):
    item = {
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "main",
        },
        "title": "Сима",
        "archived": False,
    }
    payload = {
        "provider_instance_id": "assistant",
        "resource_revision": "ws1",
        "default_conversation_id": "main",
        "conversations": [deepcopy(item)],
    }
    if change == "foreign":
        payload["conversations"][0]["conversation_ref"][
            "provider_instance_id"
        ] = "foreign"
    elif change == "duplicate":
        payload["conversations"].append(deepcopy(item))
    elif change == "missing_default":
        payload["default_conversation_id"] = "unissued"
    else:
        payload["conversations"][0]["project_id"] = "guessed"
    with pytest.raises(ConfigError):
        validate_workspace_directory_output(payload, "output")


@pytest.mark.parametrize(
    "change",
    [
        "report_body",
        "unknown_type",
        "reason_details",
        "long_reason",
        "long_code",
        "foreign_result",
        "foreign_admission",
    ],
)
def test_compact_run_rejects_raw_reports_unbounded_errors_and_foreign_refs(change):
    key = {"issuer_instance_id": "workspace", "launch_id": "a" * 64}
    ref = {"provider_instance_id": "work", "work_id": "work-1"}
    view = {
        "work_ref": ref,
        "admission": {"key": key, "work_ref": ref, "intent_sha256": "b" * 64},
        "phase": "active",
        "resource_revision": "w1",
        "cancel_requested": False,
        "reason": None,
        "accepted_result_ref": None,
        "uncertain": False,
    }
    run = {
        "key": key,
        "context_snapshot": {
            "project_ref": None,
            "project_resource_revision": None,
            "context_text": "",
            "resource_refs": [],
        },
        "observed_at": "2026-11-15T00:00:00Z",
        "work_ref": ref,
        "status": "known",
        "view": view,
        "error": None,
    }
    validate_workspace_run(run, "run")
    if change == "report_body":
        view["attempts"] = [{"report": "private execution body"}]
    elif change == "unknown_type":
        view["uncertain"] = "false"
    elif change == "reason_details":
        view["reason"] = {
            "code": "failed",
            "message": "Ошибка",
            "details": {"report": "private execution body"},
        }
    elif change == "long_reason":
        view["reason"] = {"code": "failed", "message": "🧪" * 1001}
    elif change == "long_code":
        view["reason"] = {"code": "x" * 129, "message": "Ошибка"}
    elif change == "foreign_result":
        view["accepted_result_ref"] = {
            "work_ref": {**ref, "work_id": "foreign"},
            "result_id": "result-1",
            "sha256": "c" * 64,
        }
    else:
        view["admission"] = {
            **view["admission"],
            "work_ref": {**ref, "provider_instance_id": "foreign"},
        }
    with pytest.raises(ConfigError):
        validate_workspace_run(run, "run")
