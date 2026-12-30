from __future__ import annotations

import copy

import pytest
from serafima_plugin_api import CallContext, ServiceError, identify_package
from serafima_plugin_sdk import PluginHarness

pytestmark = pytest.mark.asyncio

MODEL = "model.complete.v0"
LIST = "tools.list.v2"
CALL = "tools.call.v1"
EXECUTE = "agent.execute.v1"
LOOKUP = {
    "name": "lookup",
    "description": "Прочитать данные",
    "input_schema": {
        "type": "object",
        "properties": {"tag": {"type": "string"}},
        "required": ["tag"],
        "additionalProperties": False,
    },
}


def history(tag="one"):
    return [
        {"role": "system", "content": "Проверь данные"},
        {"role": "user", "content": tag},
    ]


def call(call_id="c1", tag="one", name="lookup"):
    return {"id": call_id, "name": name, "arguments": {"tag": tag}}


def assistant(text=None, calls=()):
    return {"role": "assistant", "content": text, "tool_calls": list(calls)}


def response(message, reason="stop"):
    return {"message": message, "finish_reason": reason}


class CatalogServices:
    def __init__(self, catalog, models=(), tools=()):
        self.catalog = catalog
        self.outcomes = {MODEL: list(models), CALL: list(tools)}
        self.records = []

    async def __call__(self, ref, payload, context):
        self.records.append((ref.contract, copy.deepcopy(payload), context))
        if ref.contract == LIST:
            assert payload == {"invocation_context": None}
            providers = (
                [
                    {
                        "provider_instance_id": "p1",
                        "tool_names": [item["name"] for item in self.catalog],
                        "status": "available",
                        "reason": None,
                    }
                ]
                if self.catalog
                else []
            )
            return {"tools": copy.deepcopy(self.catalog), "providers": providers}
        assert ref.contract in self.outcomes
        assert self.outcomes[ref.contract], f"Лишний вызов {ref.contract}"
        outcome = self.outcomes[ref.contract].pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return await outcome(payload, context)
        return copy.deepcopy(outcome)

    def calls(self, contract):
        return [payload for kind, payload, _ in self.records if kind == contract]


def agent(tmp_path, services, **limits):
    from serafima_agent_basic.plugin import create_available

    config = {"max_model_calls": 4, "max_tool_calls": 8, "max_output_tokens": 512}
    config.update(limits)
    return PluginHarness(
        create_available,
        config,
        "agent",
        tmp_path / "state",
        identify_package("serafima-agent-basic", "serafima_agent_basic"),
        stubs={"model": services, "tools_list": services, "tools_call": services},
    )


def _inp(messages):
    return {"messages": messages, "invocation_context": None}


def assert_rejected_before_model(services, error):
    assert error.value.code == "tools_protocol_error"
    assert [kind for kind, _, _ in services.records] == [LIST]
    assert services.calls(MODEL) == []
    assert services.calls(CALL) == []


async def test_identical_duplicate_names_rejected_before_model(tmp_path):
    services = CatalogServices(
        [copy.deepcopy(LOOKUP), copy.deepcopy(LOOKUP)],
        [response(assistant("готово"))],
    )
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert_rejected_before_model(services, error)


async def test_conflicting_duplicate_names_rejected_before_model(tmp_path):
    other = {
        **copy.deepcopy(LOOKUP),
        "description": "Другое описание",
        "input_schema": {"type": "object", "properties": {"id": {"type": "integer"}}},
    }
    services = CatalogServices(
        [copy.deepcopy(LOOKUP), other],
        [response(assistant("готово"))],
        [{"status": "ok", "content": "эффекта не было"}],
    )
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert_rejected_before_model(services, error)
    assert services.outcomes[CALL], "tools.call не должен был начаться"


async def test_duplicate_catalog_blocks_model_and_effects_before_tool_calls(tmp_path):
    services = CatalogServices(
        [copy.deepcopy(LOOKUP), copy.deepcopy(LOOKUP)],
        [
            response(assistant(calls=[call()]), "tool_calls"),
            response(assistant("готово")),
        ],
        [{"status": "ok", "content": "эффекта не было"}],
    )
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert_rejected_before_model(services, error)
    assert services.outcomes[CALL] == [{"status": "ok", "content": "эффекта не было"}]


async def test_unique_catalog_stops_normally(tmp_path):
    services = CatalogServices([copy.deepcopy(LOOKUP)], [response(assistant("готово"))])
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, _inp(history()))
    assert output["text"] == "готово"
    assert (output["model_calls"], output["tool_calls"]) == (1, 0)
    assert services.calls(MODEL)[0]["tools"] == [LOOKUP]


async def test_empty_catalog_stops_normally(tmp_path):
    services = CatalogServices([], [response(assistant("готово"))])
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, _inp(history()))
    assert output["text"] == "готово"
    assert (output["model_calls"], output["tool_calls"]) == (1, 0)
    assert services.calls(MODEL)[0]["tools"] == []


async def test_invalid_tool_spec_is_tools_protocol_error_before_model(tmp_path):
    broken = {**copy.deepcopy(LOOKUP), "input_schema": {"type": "string"}}
    services = CatalogServices([broken], [response(assistant("готово"))])
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert_rejected_before_model(services, error)


async def test_input_context_and_catalog_unchanged(tmp_path):
    catalog = [copy.deepcopy(LOOKUP), copy.deepcopy(LOOKUP)]
    before = copy.deepcopy(catalog)
    payload = _inp(history())
    payload_before = copy.deepcopy(payload)
    context = CallContext("run-r1", "runtime-agent", "runtime-parent")
    services = CatalogServices(catalog, [response(assistant("готово"))])
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError):
            await harness.invoke(EXECUTE, payload, context)
    assert payload == payload_before
    assert catalog == before
    assert all(ctx is context for _, _, ctx in services.records)
