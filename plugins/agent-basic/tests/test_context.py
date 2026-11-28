from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest
from serafima_plugin_api import CallContext, ServiceError, identify_package
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import PluginHarness

pytestmark = pytest.mark.asyncio

MODEL = "model.complete.v0"
LIST = "tools.list.v1"
CALL = "tools.call.v1"
EXECUTE = "agent.execute.v1"
V0_LIST = "tools.list.v0"
V0_CALL = "tools.call.v0"
V0_EXECUTE = "agent.execute.v0"
VECTORS = Path(__file__).parent / "data" / "work-vectors.json"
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
ENVELOPE = {
    "kind": "conversation",
    "conversation_ref": {"provider": "fixture", "conversation_id": "conv-1"},
    "turn_id": "turn-1",
    "reply_to": "fixture/owner_a",
}
_MISSING = object()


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


def request(invocation=ENVELOPE):
    return {"messages": history(), "invocation_context": invocation}


class RecordingServices:
    def __init__(self, models=(), tools=(), invocation=_MISSING, catalog=None):
        self.v1 = invocation is not _MISSING
        self.list_payload = {"invocation_context": invocation} if self.v1 else {}
        self.catalog = TOOLS if catalog is None else catalog
        self.outcomes = {MODEL: list(models)}
        self.outcomes[CALL if self.v1 else V0_CALL] = list(tools)
        self.records = []

    async def __call__(self, ref, payload, context):
        self.records.append((ref.contract, copy.deepcopy(payload), context))
        if ref.contract in (LIST, V0_LIST):
            assert payload == self.list_payload
            return {"tools": copy.deepcopy(self.catalog)}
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
    from serafima_agent_basic.plugin import create_with_context

    config = {"max_model_calls": 4, "max_tool_calls": 8, "max_output_tokens": 512}
    config.update(limits)
    return PluginHarness(
        create_with_context,
        config,
        "agent",
        tmp_path / "state",
        identify_package("serafima-agent-basic", "serafima_agent_basic"),
        stubs={"model": services, "tools_list": services, "tools_call": services},
    )


def agent_v0(tmp_path, services):
    from serafima_agent_basic.plugin import create

    config = {"max_model_calls": 4, "max_tool_calls": 8, "max_output_tokens": 512}
    return PluginHarness(
        create,
        config,
        "agent",
        tmp_path / "state",
        identify_package("serafima-agent-basic", "serafima_agent_basic"),
        stubs={"model": services, "tools_list": services, "tools_call": services},
    )


def boundary_cases():
    with open(VECTORS, encoding="utf-8") as handle:
        vectors = json.load(handle)["invocation_context_vectors"]
    cases = []
    for vector in vectors:
        pattern = vector["value_pattern"]
        value = {
            pattern["key"]: pattern["unit"] * pattern["repeat"] + pattern["suffix"]
        }
        assert (
            len(canonical_json(value).encode("utf-8")) == vector["canonical_utf8_bytes"]
        )
        cases.append((value, bool(vector["valid"])))
    return cases


async def test_factory_shape_is_exact(tmp_path):
    services = RecordingServices([response(assistant("готово"))], invocation=ENVELOPE)
    async with agent(tmp_path, services) as harness:
        instance = harness.snapshot().to_json()["instances"][0]
        assert instance["provides"] == ["agent.execute.v1"]
        assert instance["requires"] == {
            "model": "model.complete.v0",
            "tools_list": "tools.list.v1",
            "tools_call": "tools.call.v1",
        }
        with pytest.raises(ServiceError) as error:
            await harness.invoke(V0_EXECUTE, {"messages": history()})
    assert error.value.code == "unsupported"
    assert services.records == []


async def test_envelope_passthrough_exact_and_isolated(tmp_path):
    seen = []

    async def mutate(payload, context):
        seen.append(copy.deepcopy(payload["invocation_context"]))
        payload["invocation_context"]["kind"] = "испорчено"
        payload["invocation_context"]["extra"] = True
        return {"status": "ok", "content": "первый"}

    async def check(payload, context):
        seen.append(copy.deepcopy(payload["invocation_context"]))
        return {"status": "ok", "content": ""}

    services = RecordingServices(
        [
            response(assistant(calls=[call(), call("c2", "two")]), "tool_calls"),
            response(assistant(" готово ")),
            response(assistant(calls=[call("c3"), call("c4", "two")]), "tool_calls"),
            response(assistant(" снова готово ")),
        ],
        [mutate, check, mutate, check],
        invocation=ENVELOPE,
    )
    before = copy.deepcopy(request())
    async with agent(tmp_path, services) as harness:
        first = await harness.invoke(EXECUTE, request())
        second = await harness.invoke(EXECUTE, request())
    assert request() == before
    assert seen == [ENVELOPE, ENVELOPE, ENVELOPE, ENVELOPE]
    assert services.calls(LIST) == [
        {"invocation_context": ENVELOPE},
        {"invocation_context": ENVELOPE},
    ]
    assert services.calls(CALL) == [
        {
            "name": "lookup",
            "arguments": {"tag": "one"},
            "tool_call_id": "c1",
            "invocation_context": ENVELOPE,
        },
        {
            "name": "lookup",
            "arguments": {"tag": "two"},
            "tool_call_id": "c2",
            "invocation_context": ENVELOPE,
        },
        {
            "name": "lookup",
            "arguments": {"tag": "one"},
            "tool_call_id": "c3",
            "invocation_context": ENVELOPE,
        },
        {
            "name": "lookup",
            "arguments": {"tag": "two"},
            "tool_call_id": "c4",
            "invocation_context": ENVELOPE,
        },
    ]
    for payload in services.calls(MODEL):
        assert set(payload) == {"messages", "tools", "max_output_tokens"}
        assert payload["tools"] == TOOLS
        assert payload["max_output_tokens"] == 512
    assert first["text"] == " готово "
    assert second["text"] == " снова готово "


async def test_null_invocation_context_reaches_tools_as_null(tmp_path):
    services = RecordingServices(
        [
            response(assistant(calls=[call()]), "tool_calls"),
            response(assistant("готово")),
        ],
        [{"status": "ok", "content": "данные"}],
        invocation=None,
    )
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, request(invocation=None))
    assert output["text"] == "готово"
    assert (output["model_calls"], output["tool_calls"]) == (2, 1)
    assert services.calls(LIST) == [{"invocation_context": None}]
    assert services.calls(CALL) == [
        {
            "name": "lookup",
            "arguments": {"tag": "one"},
            "tool_call_id": "c1",
            "invocation_context": None,
        }
    ]
    assert services.calls(MODEL) == [
        {"messages": history(), "tools": TOOLS, "max_output_tokens": 512},
        {
            "messages": history()
            + [
                assistant(calls=[call()]),
                tool_message("c1", {"status": "ok", "content": "данные"}),
            ],
            "tools": TOOLS,
            "max_output_tokens": 512,
        },
    ]


@pytest.mark.parametrize("index", [0, 1])
async def test_invocation_context_byte_boundary(tmp_path, index):
    value, valid = boundary_cases()[index]
    if not valid:
        services = RecordingServices(
            [response(assistant("готово"))],
            [{"status": "ok", "content": "эффекта не было"}],
            invocation=value,
        )
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(
                    EXECUTE, {"messages": history(), "invocation_context": value}
                )
        assert error.value.code == "bad_request"
        assert services.records == []
        return
    services = RecordingServices([response(assistant("готово"))], invocation=value)
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(
            EXECUTE, {"messages": history(), "invocation_context": value}
        )
    assert output["text"] == "готово"
    assert (output["model_calls"], output["tool_calls"]) == (1, 0)
    assert services.calls(LIST) == [{"invocation_context": value}]
    assert services.calls(MODEL) == [
        {"messages": history(), "tools": TOOLS, "max_output_tokens": 512}
    ]


async def test_v0_create_never_sees_envelope(tmp_path):
    services = RecordingServices([response(assistant("готово"))])
    async with agent_v0(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(V0_EXECUTE, request())
        assert error.value.code == "bad_request"
        assert services.records == []
        output = await harness.invoke(V0_EXECUTE, {"messages": history()})
    assert output["text"] == "готово"
    assert services.calls(V0_LIST) == [{}]
    assert services.calls(V0_CALL) == []


async def test_duplicate_catalog_names_rejected_before_model(tmp_path):
    services = RecordingServices([], catalog=[TOOLS[0], TOOLS[0]], invocation=ENVELOPE)
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, request())
    assert error.value.code == "tools_protocol_error"
    assert [kind for kind, _, _ in services.records] == [LIST]


async def test_invalid_batch_rejected_before_any_tool(tmp_path):
    initial = history() + [
        assistant(calls=[call("old")]),
        tool_message("old", {"status": "ok", "content": "old"}),
        assistant("previous"),
        {"role": "user", "content": "next"},
    ]
    invalid_seconds = [
        {**call("c2"), "arguments": []},
        call("c2", name="unknown"),
        call("c1"),
        call("old"),
    ]
    for second in invalid_seconds:
        services = RecordingServices(
            [response(assistant(calls=[call(), second]), "tool_calls")],
            invocation=ENVELOPE,
        )
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(
                    EXECUTE, {"messages": initial, "invocation_context": ENVELOPE}
                )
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
        invocation=ENVELOPE,
    )
    async with agent(tmp_path, services, max_tool_calls=2) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, request())
    assert error.value.code == "agent_tool_limit"
    assert [item["tool_call_id"] for item in services.calls(CALL)] == ["c1"]
    assert len(services.calls(MODEL)) == 2
    assert services.calls(MODEL)[1]["tools"] == TOOLS


async def test_model_limit_has_no_extra_calls(tmp_path):
    services = RecordingServices(
        [response(assistant(calls=[call()]), "tool_calls")],
        [{"status": "ok", "content": "read"}],
        invocation=ENVELOPE,
    )
    async with agent(tmp_path, services, max_model_calls=1) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, request())
    assert error.value.code == "agent_model_limit"
    assert len(services.calls(MODEL)) == len(services.calls(CALL)) == 1


async def test_incomplete_finish_never_runs_tools(tmp_path):
    for reason in ("length", "filtered", "other"):
        services = RecordingServices(
            [response(assistant("partial", [call(name="unknown")]), reason)],
            invocation=ENVELOPE,
        )
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(EXECUTE, request())
        assert error.value.code == "model_incomplete"
        assert services.calls(CALL) == []
        assert len(services.calls(MODEL)) == 1


async def test_contradictory_finish_is_protocol_error(tmp_path):
    for invalid in (
        response(assistant("done", [call()]), "stop"),
        response(assistant("done"), "tool_calls"),
        response(assistant("   "), "stop"),
    ):
        services = RecordingServices([invalid], invocation=ENVELOPE)
        async with agent(tmp_path, services) as harness:
            with pytest.raises(ServiceError) as error:
                await harness.invoke(EXECUTE, request())
        assert error.value.code == "model_protocol_error"
        assert services.calls(CALL) == []


async def test_tool_error_result_is_data_for_model(tmp_path):
    result = {
        "status": "error",
        "code": "origin_required",
        "message": "инструмент требует origin",
    }
    batch = assistant(calls=[call()])
    services = RecordingServices(
        [response(batch, "tool_calls"), response(assistant("Не удалось"))],
        [result],
        invocation=ENVELOPE,
    )
    async with agent(tmp_path, services) as harness:
        output = await harness.invoke(EXECUTE, request())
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
        invocation=ENVELOPE,
    )
    async with agent(tmp_path, services) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, request())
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
    services = RecordingServices(
        models, [block] if stage == CALL else [], invocation=ENVELOPE
    )
    context = CallContext("cancel-run-v1", "cancel-agent", None)
    async with agent(tmp_path, services) as harness:
        task = asyncio.create_task(harness.invoke(EXECUTE, request(), context))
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
        assert set(payload) == {"messages", "tools", "max_output_tokens"}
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
        assert payload["invocation_context"] == ENVELOPE
        assert context is contexts[tag]
        return {"status": "ok", "content": tag}

    services = RecordingServices([model] * 4, [tool] * 2, invocation=ENVELOPE)
    inputs = {
        tag: {"messages": history(tag), "invocation_context": ENVELOPE}
        for tag in contexts
    }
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

    services = RecordingServices(
        [response(batch, "tool_calls"), terminal], results, invocation=ENVELOPE
    )
    async with agent(
        tmp_path, services, max_model_calls=2, max_tool_calls=len(results)
    ) as harness:
        output = await harness.invoke(EXECUTE, request())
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
        invocation=ENVELOPE,
    )
    async with agent(
        tmp_path, services, max_model_calls=2, max_tool_calls=1
    ) as harness:
        with pytest.raises(ServiceError) as error:
            await harness.invoke(EXECUTE, request())
    assert error.value.code == "agent_tool_limit"
    assert services.calls(MODEL)[1]["tools"] == []
    assert len(services.calls(CALL)) == 1
