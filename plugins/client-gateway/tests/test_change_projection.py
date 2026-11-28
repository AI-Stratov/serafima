from __future__ import annotations

import json
from copy import deepcopy
from importlib.resources import files
from types import SimpleNamespace

import pytest
from serafima_plugin_api import ConfigError, ServiceError

from serafima_client_gateway.change_gateway import ChangeGatewayPlugin
from serafima_client_gateway.dispatch import DispatchService

from harness_env import FakeAssistant, make_config
from test_projection import get_request, history_request


def change_trigger():
    value = json.loads(
        files("serafima_plugin_sdk")
        .joinpath("resources/change_ingress/vectors.json")
        .read_text()
    )["positive"]
    return {
        "source_kind": "change_outcome",
        "event_id": "a" * 64,
        "outcome_ref": value["outcome_ref"],
        "route_ref": value["route_ref"],
        "goal": "Настроенная инженерная задача",
        "kind": "blocked_unknown",
        "reply_to": {"route": "text:gateway-test", "destination": "c1"},
    }


def dispatch(*, changes=True):
    assistant = FakeAssistant()
    assistant.turn = assistant.turn_view(
        "c1",
        state="answered",
        reply_id="change-reply",
        text="Исход не подтверждён.",
        trigger=change_trigger(),
    )

    async def call(alias, value, context):
        return await {
            "assistant_ensure": assistant.ensure,
            "assistant_submit": assistant.submit,
            "assistant_get": assistant.get,
            "assistant_history": assistant.history,
            "assistant_cancel": assistant.cancel,
        }[alias](deepcopy(value), context)

    return (
        DispatchService(
            SimpleNamespace(instance_id="gateway-test", call=call),
            make_config(),
            outcomes=True,
            change_outcomes=changes,
        ),
        assistant,
    )


@pytest.mark.asyncio
async def test_v4_gateway_get_and_history_keep_exact_change_reference_on_existing_text_v2():
    service, assistant = dispatch()
    assert ChangeGatewayPlugin.requires["assistant_get"] == "assistant.get.v4"
    assert ChangeGatewayPlugin.requires["assistant_history"] == "assistant.history.v4"
    assert ChangeGatewayPlugin._change_outcomes is True
    entry = await service.handle(get_request(), None)
    page = await service.handle(history_request(), None)
    assert entry == page["entries"][0]
    trigger = entry["trigger"]
    assert (
        trigger["kind"] == "programmatic" and trigger["event_kind"] == "change_outcome"
    )
    assert json.loads(trigger["source_ref"]) == change_trigger()["outcome_ref"]
    assert trigger["payload"] == {"goal": change_trigger()["goal"]}
    assert (
        entry["reply"]["text"] == "Исход не подтверждён."
        and assistant.submit_count == 0
    )
    assert [name for name, _ in assistant.calls] == [
        "ensure",
        "get",
        "ensure",
        "history",
    ]


@pytest.mark.asyncio
async def test_old_v3_reader_refuses_change_instead_of_failure_cast_and_ordinary_text_still_works():
    service, assistant = dispatch(changes=False)
    for request in (get_request(), history_request()):
        with pytest.raises(ServiceError) as error:
            await service.handle(request, None)
        assert error.value.code == "failed"
    assistant.turn = assistant.turn_view("c1")
    assert (await service.handle(get_request(), None))["trigger"][
        "kind"
    ] == "user_input"
    assert assistant.submit_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["foreign_turn", "unknown_owner_error"])
async def test_v4_poll_refuses_uncorrelated_or_unknown_owner_result_without_empty_history(
    mode,
):
    service, assistant = dispatch()
    if mode == "foreign_turn":
        assistant.turn["conversation_id"] = "foreign"
    else:
        assistant.get_error = ServiceError(
            "unexpected_owner_failure", "Private owner diagnostic", {}
        )
    with pytest.raises(ServiceError) as error:
        await service.handle(get_request(), None)
    assert error.value.code == "failed" and assistant.submit_count == 0
    assert "Private owner" not in error.value.message


def test_change_reader_cannot_be_selected_for_text_v1():
    with pytest.raises(ConfigError):
        DispatchService(
            SimpleNamespace(call=None),
            make_config(),
            outcomes=False,
            change_outcomes=True,
        )
