from __future__ import annotations

import asyncio
import copy
import json

import pytest
from serafima_plugin_api import CallContext, ServiceError, identify_package
from serafima_plugin_sdk import PluginHarness

pytestmark = pytest.mark.asyncio

MODEL = "model.complete.v0"
LIST = "tools.list.v2"
CALL = "tools.call.v1"
EXECUTE = "agent.execute.v1"
TOOLS = [
    {
        "name": "lookup",
        "description": "Прочитать данные",
        "input_schema": {
            "type": "object",
            "properties": {"tag": {"type": "string"}},
            "required": ["tag"],
            "additionalProperties": False,
        },
    }
]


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


def tool_message(call_id, result):
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(
            result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ),
    }


class RecordingServices:
    def __init__(self, models=(), tools=()):
        self.outcomes = {MODEL: list(models), CALL: list(tools)}
        self.records = []

    async def __call__(self, ref, payload, context):
        self.records.append((ref.contract, copy.deepcopy(payload), context))
        if ref.contract == LIST:
            assert payload == {"invocation_context": None}
            return {
                "tools": copy.deepcopy(TOOLS),
                "providers": [
                    {
                        "provider_instance_id": "p1",
                        "tool_names": [item["name"] for item in TOOLS],
                        "status": "available",
                        "reason": None,
                    }
                ],
            }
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


async def test_two_calls_in_order_and_input_unchanged(tmp_path):
    initial = history()
    before = copy.deepcopy(initial)
    batch = assistant(calls=[call(), call("c2", "two")])
    final = assistant(" готово ")
    services = RecordingServices(
        [response(batch, "tool_calls"), response(final)],
        [{"status": "ok", "content": "первый"}, {"status": "ok", "content": ""}],
    )
    context = CallContext("run-one", "runtime-agent", "runtime-parent")
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, _inp(initial), context)
    delta = [
        batch,
        tool_message("c1", {"status": "ok", "content": "первый"}),
        tool_message("c2", {"status": "ok", "content": ""}),
        final,
    ]
    assert output == {
        "text": " готово ",
        "appended_messages": delta,
        "model_calls": 2,
        "tool_calls": 2,
    }
    assert initial == before
    assert services.calls(CALL) == [
        {
            "name": "lookup",
            "arguments": {"tag": "one"},
            "tool_call_id": "c1",
            "invocation_context": None,
        },
        {
            "name": "lookup",
            "arguments": {"tag": "two"},
            "tool_call_id": "c2",
            "invocation_context": None,
        },
    ]
    assert services.calls(MODEL)[1]["messages"] == initial + delta[:-1]
    assert [kind for kind, _, _ in services.records] == [
        LIST,
        MODEL,
        CALL,
        CALL,
        MODEL,
    ]
    assert all(ctx is context for _, _, ctx in services.records)


async def test_invalid_batch_rejected_before_any_tool(tmp_path):
    initial = history() + [
        assistant(calls=[call("old")]),
        tool_message("old", {"status": "ok", "content": "old"}),
        assistant("previous"),
        {"role": "user", "content": "next"},
    ]
    invalid_seconds = [
        {**call("c2"), "arguments": []},
        call("c1"),
        call("old"),
    ]
    for second in invalid_seconds:
        services = RecordingServices(
            [response(assistant(calls=[call(), second]), "tool_calls")]
        )
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(EXECUTE, _inp(initial))
        assert error.value.code == "model_protocol_error"
        assert services.calls(CALL) == []
        assert len(services.calls(MODEL)) == 1


async def test_next_batch_never_starts_without_tool_budget(tmp_path):
    services = RecordingServices(
        [
            response(assistant(calls=[call()]), "tool_calls"),
            response(assistant(calls=[call("c2"), call("c3")]), "tool_calls"),
        ],
        [{"status": "ok", "content": "first"}],
    )
    async with agent(tmp_path, services, max_tool_calls=2) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert error.value.code == "agent_tool_limit"
    assert [item["tool_call_id"] for item in services.calls(CALL)] == ["c1"]
    assert len(services.calls(MODEL)) == 2
    assert services.calls(MODEL)[1]["tools"] == TOOLS


async def test_model_limit_has_no_extra_calls(tmp_path):
    services = RecordingServices(
        [response(assistant(calls=[call()]), "tool_calls")],
        [{"status": "ok", "content": "read"}],
    )
    async with agent(tmp_path, services, max_model_calls=1) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert error.value.code == "agent_model_limit"
    assert len(services.calls(MODEL)) == len(services.calls(CALL)) == 1


async def test_incomplete_finish_never_runs_tools(tmp_path):
    for reason in ("filtered", "other"):
        services = RecordingServices(
            [response(assistant("partial", [call(name="unknown")]), reason)]
        )
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(EXECUTE, _inp(history()))
        assert error.value.code == "model_incomplete"
        assert services.calls(CALL) == []
        assert len(services.calls(MODEL)) == 1


async def test_length_finish_auto_continues_and_exhausts_without_crash(tmp_path):
    services = RecordingServices(
        [
            response(assistant("Half", [call(name="unknown")]), "length"),
            response(assistant("Done"), "stop"),
        ]
    )
    async with agent(tmp_path / "ok", services, max_model_calls=3) as harness:
        output = await harness.invoke(EXECUTE, _inp(history()))
    assert services.calls(CALL) == []
    assert output["text"] == "Half\nDone"
    assert output["model_calls"] == 2
    assert all(m["role"] in ("assistant", "tool") for m in output["appended_messages"])

    exhausted = RecordingServices(
        [
            response(assistant(None), "length"),
            response(assistant(None), "length"),
        ]
    )
    async with agent(tmp_path / "cap", exhausted, max_model_calls=2) as harness:
        out_cap = await harness.invoke(EXECUTE, _inp(history()))
    assert out_cap["model_calls"] == 2
    assert out_cap["text"]
    assert all(m["role"] in ("assistant", "tool") for m in out_cap["appended_messages"])


async def test_contradictory_finish_is_protocol_error(tmp_path):
    for invalid in (
        response(assistant("done", [call()]), "stop"),
        response(assistant("done"), "tool_calls"),
        response(assistant("   "), "stop"),
    ):
        services = RecordingServices([invalid])
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(EXECUTE, _inp(history()))
        assert error.value.code == "model_protocol_error"
        assert services.calls(CALL) == []


async def test_tool_error_result_is_data_for_model(tmp_path):
    result = {"status": "error", "code": "invalid_arguments", "message": "нет данных"}
    batch = assistant(calls=[call()])
    services = RecordingServices(
        [response(batch, "tool_calls"), response(assistant("Не удалось"))],
        [result],
    )
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, _inp(history()))
    assert services.calls(MODEL)[1]["messages"] == history() + [
        batch,
        tool_message("c1", result),
    ]
    assert output["text"] == "Не удалось"
    assert (output["model_calls"], output["tool_calls"]) == (2, 1)


async def test_service_error_stops_batch_and_keeps_code(tmp_path):
    failure = ServiceError(
        "unknown_outcome", "Соединение потеряно", {"operation": "op-7"}
    )
    services = RecordingServices(
        [response(assistant(calls=[call(), call("c2"), call("c3")]), "tool_calls")],
        [{"status": "ok", "content": "first"}, failure],
    )
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert error.value.code == failure.code
    assert error.value.details == failure.details
    assert [item["tool_call_id"] for item in services.calls(CALL)] == ["c1", "c2"]
    assert len(services.calls(MODEL)) == 1


async def assert_cancellation(tmp_path, stage):
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def block(payload, context):
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    models = (
        [block]
        if stage == MODEL
        else [response(assistant(calls=[call()]), "tool_calls")]
    )
    services = RecordingServices(models, [block] if stage == CALL else [])
    context = CallContext("cancel-run", "cancel-agent", None)
    async with agent(tmp_path, services) as harness:
        task = asyncio.create_task(harness.invoke(EXECUTE, _inp(history()), context))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            before = list(services.records)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            assert cancelled.is_set()
            assert services.records == before
            assert all(ctx is context for _, _, ctx in services.records)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_cancellation_during_model_reaches_child(tmp_path):
    await assert_cancellation(tmp_path, MODEL)


async def test_cancellation_during_tool_never_starts_next_step(tmp_path):
    await assert_cancellation(tmp_path, CALL)


async def test_concurrent_executes_are_isolated(tmp_path):
    both_entered = asyncio.Event()
    entered = set()
    contexts = {
        tag: CallContext(f"run-{tag}", f"agent-{tag}", None) for tag in ("one", "two")
    }

    async def model(payload, context):
        tag = payload["messages"][1]["content"]
        assert context is contexts[tag]
        assert payload["tools"] == TOOLS
        assert payload["max_output_tokens"] == 512
        if len(payload["messages"]) == 2:
            entered.add(tag)
            if len(entered) == 2:
                both_entered.set()
            await asyncio.wait_for(both_entered.wait(), 2)
            return response(assistant(calls=[call(tag=tag)]), "tool_calls")
        assert payload["messages"] == history(tag) + [
            assistant(calls=[call(tag=tag)]),
            tool_message("c1", {"status": "ok", "content": tag}),
        ]
        return response(assistant(f"done-{tag}"))

    async def tool(payload, context):
        tag = payload["arguments"]["tag"]
        assert context is contexts[tag]
        return {"status": "ok", "content": tag}

    services = RecordingServices([model] * 4, [tool] * 2)
    inputs = {tag: _inp(history(tag)) for tag in contexts}
    before = copy.deepcopy(inputs)
    async with agent(tmp_path, services) as harness:
        outputs = await asyncio.gather(
            *(harness.invoke(EXECUTE, inputs[tag], contexts[tag]) for tag in contexts)
        )
    assert inputs == before
    assert entered == {"one", "two"}
    for tag, output in zip(contexts, outputs):
        assert output == {
            "text": f"done-{tag}",
            "appended_messages": [
                assistant(calls=[call(tag=tag)]),
                tool_message("c1", {"status": "ok", "content": tag}),
                assistant(f"done-{tag}"),
            ],
            "model_calls": 2,
            "tool_calls": 1,
        }
        records = [kind for kind, _, ctx in services.records if ctx is contexts[tag]]
        assert records == [LIST, MODEL, CALL, MODEL]


@pytest.mark.parametrize(
    "results",
    [
        [
            {
                "status": "error",
                "code": "invalid_pagination",
                "message": "GitLab не вернул страницу",
            }
        ],
        [{"status": "ok", "content": "данные"}],
        [
            {"status": "ok", "content": "первая страница"},
            {
                "status": "error",
                "code": "invalid_pagination",
                "message": "Нет второй страницы",
            },
        ],
    ],
    ids=["tool-error", "tool-success", "exact-batch-budget"],
)
async def test_exhausted_tool_budget_requests_terminal_answer_with_original_results(
    tmp_path, results
):
    batch = assistant(calls=[call(f"c{index + 1}") for index in range(len(results))])
    expected = (
        history()
        + [batch]
        + [
            tool_message(f"c{index + 1}", result)
            for index, result in enumerate(results)
        ]
    )
    final = "Результат инструмента сохранён в ответе"

    async def terminal(payload, context):
        assert payload["tools"] == []
        assert payload["messages"] == expected
        assert payload["max_output_tokens"] == 512
        return response(assistant(final))

    services = RecordingServices([response(batch, "tool_calls"), terminal], results)
    async with agent(
        tmp_path, services, max_model_calls=2, max_tool_calls=len(results)
    ) as harness:
        output = await harness.invoke(EXECUTE, _inp(history()))
    assert services.calls(MODEL)[0]["tools"] == TOOLS
    assert len(services.calls(LIST)) == 1
    assert len(services.calls(CALL)) == len(results)
    assert output["text"] == final
    assert (output["model_calls"], output["tool_calls"]) == (2, len(results))
    assert output["appended_messages"] == expected[len(history()) :] + [
        assistant(final)
    ]


async def test_exhausted_budget_still_blocks_a_model_which_calls_unadvertised_tools(
    tmp_path,
):
    first = {"status": "error", "code": "invalid_pagination", "message": "Нет страницы"}
    services = RecordingServices(
        [
            response(assistant(calls=[call()]), "tool_calls"),
            response(assistant(calls=[call("c2")]), "tool_calls"),
        ],
        [first],
    )
    async with agent(
        tmp_path, services, max_model_calls=2, max_tool_calls=1
    ) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, _inp(history()))
    assert error.value.code == "agent_tool_limit"
    assert services.calls(MODEL)[1]["tools"] == []
    assert len(services.calls(CALL)) == 1
