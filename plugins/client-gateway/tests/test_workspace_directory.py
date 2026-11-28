from copy import deepcopy
from types import SimpleNamespace

import pytest

from serafima_client_gateway.directory import parse_directory
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import json_copy
from serafima_client_gateway.directory import WorkspaceDirectory

from harness_env import TestEnv as GatewayEnv


def directory():
    return {
        "provider_instance_id": "assistant",
        "resource_revision": "ws2",
        "default_conversation_id": "first",
        "conversations": [
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "first",
                },
                "title": "Сима",
                "archived": False,
            },
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "old",
                },
                "title": "Старое обсуждение",
                "archived": True,
            },
        ],
    }


def test_issued_archived_scopes_remain_authorized_for_delivery():
    parsed = parse_directory(directory(), "assistant")
    assert parsed.conversation_ids == {"first", "old"}
    assert "guessed" not in parsed.conversation_ids


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(provider_instance_id="foreign"),
        lambda value: value.update(resource_revision="ws0"),
        lambda value: value.update(default_conversation_id="guessed"),
        lambda value: value.update(project_id="valid-project"),
        lambda value: value["conversations"].append(
            deepcopy(value["conversations"][0])
        ),
        lambda value: value["conversations"][0]["conversation_ref"].update(
            provider_instance_id="foreign"
        ),
        lambda value: value["conversations"][0].update(pending=True),
        lambda value: value["conversations"][0].update(archived="false"),
        lambda value: value["conversations"][0]["conversation_ref"].update(
            conversation_id="invalid/id"
        ),
    ],
)
def test_directory_rejects_unknown_scope_or_provider_before_publication(mutate):
    value = directory()
    mutate(value)
    with pytest.raises(ConfigError):
        parse_directory(value, "assistant")


@pytest.mark.asyncio
async def test_directory_reloads_authority_and_never_issues_guessed_scope(tmp_path):
    current = directory()
    calls = []

    async def read(payload, context):
        calls.append(("workspace_directory", payload))
        return json_copy(current)

    env = GatewayEnv(tmp_path, {"workspace_directory": read})
    env.bind_plugin(
        SimpleNamespace(plugin_id="workspace-gateway", provides={}, requires={})
    )
    env._instance_json["bindings"] = {
        alias: "assistant"
        for alias in (
            "assistant_ensure",
            "assistant_submit",
            "assistant_cancel",
            "assistant_get",
            "assistant_history",
        )
    }
    authority = WorkspaceDirectory(env)
    with pytest.raises(ServiceError) as exc:
        await authority.authorize("guessed")
    assert exc.value.code == "not_found"
    assert calls == [("workspace_directory", {})]
    await authority.authorize("old")
    current["conversations"] = current["conversations"][:1]
    with pytest.raises(ServiceError) as exc:
        await authority.authorize("old")
    assert exc.value.code == "not_found"
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_directory_mismatched_binding_refuses_before_source_call(tmp_path):
    calls = []

    async def read(payload, context):
        calls.append(payload)
        return directory()

    env = GatewayEnv(tmp_path, {"workspace_directory": read})
    env.bind_plugin(
        SimpleNamespace(plugin_id="workspace-gateway", provides={}, requires={})
    )
    env._instance_json["bindings"] = {
        "assistant_ensure": "assistant",
        "assistant_submit": "foreign",
    }
    with pytest.raises(ServiceError) as exc:
        await WorkspaceDirectory(env).read()
    assert exc.value.code == "directory_unavailable"
    assert calls == []
