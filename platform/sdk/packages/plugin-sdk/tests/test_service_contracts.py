import asyncio

import pytest

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_sdk import (
    AgentClient,
    ModelClient,
    ToolsClient,
    validate_call_input,
    validate_complete_input,
    validate_complete_output,
    validate_execute_input,
    validate_execute_output,
    validate_history,
    validate_list_output,
    validate_message,
    validate_tool_result,
    validate_tool_spec,
)

CTX = CallContext(run_id="r1", call_id="c1", parent_call_id=None)


def system(content="sys"):
    return {"role": "system", "content": content}


def user(content="task"):
    return {"role": "user", "content": content}


def assistant(content=None, calls=()):
    return {"role": "assistant", "content": content, "tool_calls": list(calls)}


def tool(call_id="c1", content="{}"):
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def call(call_id="c1", name="gitlab_pipelines"):
    return {"id": call_id, "name": name, "arguments": {}}


DEFAULT_SCHEMA = {"type": "object"}


def spec(name="gitlab_pipelines", schema=DEFAULT_SCHEMA):
    return {
        "name": name,
        "description": "Прочитать состояние пайплайна",
        "input_schema": schema,
    }


def with_extra(item, key="extra"):
    item = dict(item)
    item[key] = 1
    return item


def agent_history():
    return [
        system(),
        user(),
        assistant(calls=[call()]),
        tool(),
        assistant("done"),
        user("next"),
    ]


def model_history():
    return [system(), user(), assistant(calls=[call()]), tool()]


def agent_output(text="итог", appended=None):
    return {
        "text": text,
        "appended_messages": [assistant(text)] if appended is None else appended,
        "model_calls": 2,
        "tool_calls": 1,
    }


def model_output(message, reason):
    return {"message": message, "finish_reason": reason}


def test_agent_history_closed_with_last_user_accepted():
    history = agent_history()
    result = validate_execute_input({"messages": history}, "input")
    assert result["messages"] == history


def test_agent_history_value_not_trimmed():
    result = validate_execute_input({"messages": [system(), user(" задача ")]}, "input")
    assert result["messages"][1]["content"] == " задача "


def test_model_accepts_history_ending_with_closed_tool_batch():
    validate_complete_input(
        {
            "messages": model_history(),
            "tools": [spec()],
            "max_output_tokens": 512,
        },
        "input",
    )
    with pytest.raises(ConfigError, match="заканчиваться user"):
        validate_execute_input({"messages": model_history()}, "input")


def test_duplicate_call_id_across_batches_rejected():
    history = [
        system(),
        user(),
        assistant(calls=[call("c1")]),
        tool("c1"),
        assistant(calls=[call("c1")]),
        tool("c1"),
        user("next"),
    ]
    with pytest.raises(ConfigError, match="повтор tool_call_id"):
        validate_history(history, "messages", require_last_user=True)


def test_duplicate_call_id_in_one_batch_rejected():
    history = [
        system(),
        user(),
        assistant(calls=[call("c1"), call("c1")]),
        tool("c1"),
        tool("c1"),
        user("next"),
    ]
    with pytest.raises(ConfigError, match="повтор tool_call_id"):
        validate_history(history, "messages", require_last_user=True)


def test_tool_without_expected_call_rejected():
    history = [system(), user(), assistant("без вызовов"), tool("c1"), user("next")]
    with pytest.raises(ConfigError, match="вне ответа"):
        validate_history(history, "messages", require_last_user=True)


def test_unclosed_batch_rejected():
    history = [system(), user(), assistant(calls=[call("c1")])]
    with pytest.raises(ConfigError, match="tool сообщения"):
        validate_history(history, "messages", require_last_user=True)


def test_user_between_call_and_result_rejected():
    history = [
        system(),
        user(),
        assistant(calls=[call("c1")]),
        user("вклинилась"),
        tool("c1"),
        user("next"),
    ]
    with pytest.raises(ConfigError, match="tool сообщения"):
        validate_history(history, "messages", require_last_user=True)


def test_results_out_of_order_rejected():
    history = [
        system(),
        user(),
        assistant(calls=[call("c1"), call("c2")]),
        tool("c2"),
        tool("c1"),
        user("next"),
    ]
    with pytest.raises(ConfigError, match="tool сообщения"):
        validate_history(history, "messages", require_last_user=True)


def test_missing_second_result_rejected():
    history = [
        system(),
        user(),
        assistant(calls=[call("c1"), call("c2")]),
        tool("c1"),
        user("next"),
    ]
    with pytest.raises(ConfigError, match="tool сообщения"):
        validate_history(history, "messages", require_last_user=True)


def test_history_requires_single_leading_system():
    for history in ([user()], [user(), system()], [system(), system(), user()]):
        with pytest.raises(ConfigError):
            validate_history(history, "messages", require_last_user=True)


def test_history_requires_user():
    with pytest.raises(ConfigError, match="user"):
        validate_history([system()], "messages", require_last_user=True)


def test_assistant_without_calls_requires_content():
    history = [system(), user(), assistant(None), user("next")]
    with pytest.raises(ConfigError, match="непустой content"):
        validate_history(history, "messages", require_last_user=True)


@pytest.mark.parametrize(
    "message",
    [
        with_extra(system()),
        with_extra(user()),
        with_extra(assistant("текст")),
        with_extra(assistant(calls=[call()])),
        with_extra(tool()),
        assistant(calls=[with_extra(call())]),
    ],
)
def test_unknown_message_fields_rejected(message):
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_message(message, "m")


def test_unknown_envelope_fields_rejected():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_execute_input({"messages": agent_history(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_execute_output(with_extra(agent_output()), "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_complete_input(
            with_extra(
                {"messages": model_history(), "tools": [spec()], "max_output_tokens": 8}
            ),
            "input",
        )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_complete_output(
            with_extra(model_output(assistant("готово"), "stop")), "output"
        )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_call_input(
            with_extra({"name": "a", "arguments": {}, "tool_call_id": "c1"}), "input"
        )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_tool_result(
            with_extra({"status": "ok", "content": "готово"}), "output"
        )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_list_output(with_extra({"tools": [spec()]}), "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_tool_spec(with_extra(spec()), "spec")


def test_missing_fields_rejected():
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_execute_input({}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_tool_result({"status": "ok"}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_tool_result({"status": "error", "code": "x"}, "output")


def test_bool_counters_rejected():
    with pytest.raises(ConfigError, match="целым числом"):
        validate_execute_output({**agent_output(), "model_calls": True}, "output")


@pytest.mark.parametrize("value", [True, 0, -1, "512", 1.5, None])
def test_max_output_tokens_requires_positive_int(value):
    with pytest.raises(ConfigError):
        validate_complete_input(
            {
                "messages": model_history(),
                "tools": [spec()],
                "max_output_tokens": value,
            },
            "input",
        )


def test_non_json_values_rejected():
    for message in (
        {"role": "user", "content": 5},
        {"role": "user", "content": None},
        {"role": "user", "content": ["x"]},
        {"role": "tool", "tool_call_id": "c1", "content": {}},
        {"role": "unknown", "content": "x"},
        5,
        "нет",
        [system()],
    ):
        with pytest.raises(ConfigError):
            validate_message(message, "m")
    with pytest.raises(ConfigError):
        validate_history("нет", "messages", require_last_user=True)
    with pytest.raises(ConfigError):
        validate_call_input(
            {"name": "a", "arguments": [], "tool_call_id": "c1"}, "input"
        )


def test_string_bang_rejects_blank_only():
    with pytest.raises(ConfigError, match="непустой строкой"):
        validate_message({"role": "user", "content": "   "}, "m")


@pytest.mark.parametrize("name", ["", "Git", "1a", "a-b", "a b", "a" * 65, "тул"])
def test_bad_tool_names_rejected(name):
    with pytest.raises(ConfigError, match="spec.name"):
        validate_tool_spec(spec(name), "spec")


@pytest.mark.parametrize("name", ["a", "a" * 64, "gitlab_pipelines_2"])
def test_good_tool_names_accepted(name):
    validate_tool_spec(spec(name), "spec")


@pytest.mark.parametrize(
    "schema", [{}, {"type": "string"}, {"type": "array"}, "object", None]
)
def test_input_schema_requires_object_type(schema):
    with pytest.raises(ConfigError, match="input_schema"):
        validate_tool_spec(spec(schema=schema), "spec")


def test_input_schema_extra_keywords_passed_as_is():
    schema = {
        "type": "object",
        "properties": {"project": {"type": "string"}},
        "required": ["project"],
        "additionalProperties": False,
    }
    result = validate_tool_spec(spec(schema=schema), "spec")
    assert result["input_schema"] == schema


def test_tool_result_ok_and_error_accepted():
    assert (
        validate_tool_result({"status": "ok", "content": "готово"}, "output")["content"]
        == "готово"
    )
    assert (
        validate_tool_result({"status": "ok", "content": ""}, "output")["content"] == ""
    )
    result = validate_tool_result(
        {"status": "error", "code": "invalid_arguments", "message": "плохие аргументы"},
        "output",
    )
    assert result["code"] == "invalid_arguments"


@pytest.mark.parametrize(
    "result",
    [
        {"status": "ok", "content": 5},
        {"status": "ok", "content": None},
        {"status": "error", "code": "", "message": "m"},
        {"status": "error", "code": "x", "message": "  "},
        {"status": "failed", "content": "готово"},
    ],
)
def test_bad_tool_results_rejected(result):
    with pytest.raises(ConfigError):
        validate_tool_result(result, "output")


def test_list_output():
    result = validate_list_output({"tools": [spec(), spec("second_tool")]}, "output")
    assert [item["name"] for item in result["tools"]] == [
        "gitlab_pipelines",
        "second_tool",
    ]
    with pytest.raises(ConfigError, match="массивом"):
        validate_list_output({"tools": spec()}, "output")


@pytest.mark.parametrize(
    "message,reason",
    [
        (assistant("готово"), "stop"),
        (assistant(None, [call()]), "tool_calls"),
        (assistant("", [call()]), "tool_calls"),
        (assistant(None), "length"),
        (assistant("частичный текст", [call()]), "length"),
        (assistant(None), "filtered"),
        (assistant(None, [call(), call("c2")]), "other"),
    ],
)
def test_model_output_form_accepts(message, reason):
    validate_complete_output(model_output(message, reason), "output")


@pytest.mark.parametrize(
    "message,reason",
    [
        (assistant("готово", [call()]), "stop"),
        (assistant(None), "stop"),
        (assistant("   "), "stop"),
        (assistant(None), "tool_calls"),
        (assistant("готово"), "unknown"),
    ],
)
def test_model_output_semantics_rejected(message, reason):
    with pytest.raises(ConfigError):
        validate_complete_output(model_output(message, reason), "output")


@pytest.mark.parametrize("role", ["user", "tool", "system", "invalid"])
def test_complete_output_requires_assistant_role(role):
    message = {"role": role, "content": "done", "tool_calls": []}
    with pytest.raises(ConfigError, match="role"):
        validate_complete_output(model_output(message, "stop"), "output")


def test_model_response_not_checked_as_history():
    result = validate_complete_output(
        model_output(assistant(None, [call()]), "tool_calls"), "output"
    )
    assert result["message"]["tool_calls"][0]["id"] == "c1"


def test_execute_output_appended_messages_are_plain_messages():
    appended = [
        assistant(None, [call("c1")]),
        tool("c1", '{"status": "ok"}'),
        assistant("итог"),
    ]
    result = validate_execute_output(
        agent_output(text="итог", appended=appended), "output"
    )
    assert result["appended_messages"] == appended


def test_execute_output_requires_text_and_non_negative_counters():
    with pytest.raises(ConfigError, match="непустой строкой"):
        validate_execute_output(agent_output(text="  "), "output")
    with pytest.raises(ConfigError, match="отрицательным"):
        validate_execute_output({**agent_output(), "tool_calls": -1}, "output")


def executed_output_variants():
    return [
        agent_output(text="done", appended=[]),
        agent_output(text="done", appended=[assistant("different")]),
        agent_output(text="done", appended=[system(), user(), assistant("done")]),
        agent_output(text="done", appended=[assistant(None, [call("c1")])]),
        agent_output(text="done", appended=[tool("c1"), assistant("done")]),
    ]


@pytest.mark.parametrize("output", executed_output_variants())
def test_incomplete_execute_output_rejected(output):
    with pytest.raises(ConfigError):
        validate_execute_output(output, "output")


@pytest.mark.parametrize(
    "appended,text",
    [
        ([assistant("done")], "done"),
        ([assistant(None, [call("c1")]), tool("c1"), assistant("done")], "done"),
        (
            [
                assistant(None, [call("c1")]),
                tool("c1"),
                assistant(None, [call("c2")]),
                tool("c2"),
                assistant("done"),
            ],
            "done",
        ),
    ],
)
def test_complete_execute_output_accepted(appended, text):
    output = agent_output(text=text, appended=appended)
    assert validate_execute_output(output, "output") == output


def test_execute_output_text_value_not_trimmed():
    output = agent_output(text=" итог ", appended=[assistant(" итог ")])
    assert validate_execute_output(output, "output")["text"] == " итог "


def test_execute_output_rejects_reused_input_call_id():
    output = agent_output(
        text="done",
        appended=[assistant(None, [call("c1")]), tool("c1"), assistant("done")],
    )
    with pytest.raises(ConfigError, match="повтор tool_call_id"):
        validate_execute_output(output, "output", used_ids={"c1"})


class Recorder:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.mutates = False

    async def __call__(self, payload, context):
        self.calls.append((payload, context))
        if self.mutates and len(self.calls) == 1:
            payload["messages"][0]["content"] = "ИЗМЕНЕНО"
            payload["messages"].append({"role": "user", "content": "инъекция"})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.mark.asyncio
async def test_agent_client_sends_exact_payload_and_context():
    recorder = Recorder(agent_output())
    history = agent_history()
    result = await AgentClient(recorder).execute(history, CTX)
    assert recorder.calls == [({"messages": history}, CTX)]
    assert result == agent_output()


@pytest.mark.asyncio
async def test_agent_client_passes_none_context():
    recorder = Recorder(agent_output())
    await AgentClient(recorder).execute(agent_history(), None)
    assert recorder.calls[0][1] is None


@pytest.mark.asyncio
async def test_agent_client_bad_input_skips_caller():
    recorder = Recorder()
    client = AgentClient(recorder)
    for messages in ([], [user()], [{"role": "system", "content": "sys"}]):
        with pytest.raises(ServiceError) as exc_info:
            await client.execute(messages, None)
        assert exc_info.value.code == "bad_request"
    assert recorder.calls == []


@pytest.mark.asyncio
async def test_model_client_sends_exact_payload():
    recorder = Recorder(model_output(assistant("готово"), "stop"))
    tools = [spec()]
    result = await ModelClient(recorder).complete(model_history(), tools, 512, CTX)
    assert recorder.calls == [
        (
            {
                "messages": model_history(),
                "tools": tools,
                "max_output_tokens": 512,
            },
            CTX,
        )
    ]
    assert result["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_model_client_bad_input_skips_caller():
    recorder = Recorder()
    client = ModelClient(recorder)
    for tools, max_tokens in (
        ([spec("Bad-Name")], 512),
        ([[{"name": "a"}]], 512),
        ([spec()], 0),
        ([spec()], True),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(model_history(), tools, max_tokens, None)
        assert exc_info.value.code == "bad_request"
    assert recorder.calls == []


@pytest.mark.asyncio
async def test_tools_list_sends_empty_payload_and_validates_output():
    recorder = Recorder({"tools": [spec()]})
    result = await ToolsClient(recorder, Recorder()).list(CTX)
    assert recorder.calls == [({}, CTX)]
    assert result["tools"][0]["name"] == "gitlab_pipelines"


@pytest.mark.asyncio
async def test_tools_call_returns_both_tool_results():
    arguments = {"project": "nimbus/nimbus-web"}
    error_caller = Recorder(
        {"status": "error", "code": "invalid_arguments", "message": "плохие аргументы"}
    )
    result = await ToolsClient(Recorder(), error_caller).call(
        "gitlab_pipelines", arguments, "c1", CTX
    )
    assert error_caller.calls == [
        (
            {"name": "gitlab_pipelines", "arguments": arguments, "tool_call_id": "c1"},
            CTX,
        )
    ]
    assert result["status"] == "error"
    ok_caller = Recorder({"status": "ok", "content": "готово"})
    ok_result = await ToolsClient(Recorder(), ok_caller).call(
        "gitlab_pipelines", {}, "c2", None
    )
    assert ok_result == {"status": "ok", "content": "готово"}


@pytest.mark.asyncio
async def test_tools_call_bad_input_skips_caller():
    call_recorder = Recorder()
    client = ToolsClient(Recorder(), call_recorder)
    for name, arguments, tool_call_id in (
        ("Bad-Name", {}, "c1"),
        ("ok_name", [], "c1"),
        ("ok_name", {}, "  "),
        ("ok_name", {}, ""),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.call(name, arguments, tool_call_id, None)
        assert exc_info.value.code == "bad_request"
    assert call_recorder.calls == []


@pytest.mark.asyncio
async def test_non_json_arguments_rejected_before_caller():
    call_recorder = Recorder()
    with pytest.raises(ServiceError) as exc_info:
        await ToolsClient(Recorder(), call_recorder).call(
            "a", {"x": object()}, "c1", None
        )
    assert exc_info.value.code == "bad_request"
    assert call_recorder.calls == []


@pytest.mark.asyncio
async def test_bad_output_maps_to_protocol_codes():
    with pytest.raises(ServiceError) as exc_info:
        await AgentClient(Recorder({"text": ""})).execute(agent_history(), None)
    assert exc_info.value.code == "agent_protocol_error"
    with pytest.raises(ServiceError) as exc_info:
        await ModelClient(Recorder(model_output(assistant("готово"), "wat"))).complete(
            model_history(), [spec()], 512, None
        )
    assert exc_info.value.code == "model_protocol_error"
    with pytest.raises(ServiceError) as exc_info:
        await ToolsClient(Recorder(), Recorder({"status": "ok"})).call(
            "a", {}, "c1", None
        )
    assert exc_info.value.code == "tools_protocol_error"


@pytest.mark.asyncio
async def test_service_error_from_caller_propagates():
    failure = ServiceError("upstream_down", "недоступен", {"attempt": 1})
    with pytest.raises(ServiceError) as exc_info:
        await AgentClient(Recorder(failure)).execute(agent_history(), None)
    assert exc_info.value is failure


@pytest.mark.asyncio
async def test_cancelled_error_from_caller_propagates():
    with pytest.raises(asyncio.CancelledError):
        await ModelClient(Recorder(asyncio.CancelledError())).complete(
            model_history(), [spec()], 512, None
        )
    with pytest.raises(asyncio.CancelledError):
        await ToolsClient(Recorder(asyncio.CancelledError()), Recorder()).list(None)


@pytest.mark.asyncio
async def test_caller_mutation_does_not_distort_client_data():
    recorder = Recorder(agent_output(), agent_output())
    recorder.mutates = True
    client = AgentClient(recorder)
    history = agent_history()
    await client.execute(history, None)
    assert history[0]["content"] == "sys"
    assert len(history) == 6
    await client.execute(history, None)
    assert recorder.calls[0][0]["messages"][0]["content"] == "ИЗМЕНЕНО"
    assert recorder.calls[1][0]["messages"][0]["content"] == "sys"
    assert recorder.calls[0][0] is not recorder.calls[1][0]


@pytest.mark.parametrize("output", executed_output_variants())
@pytest.mark.asyncio
async def test_agent_client_rejects_incomplete_result(output):
    with pytest.raises(ServiceError) as exc_info:
        await AgentClient(Recorder(output)).execute(agent_history(), None)
    assert exc_info.value.code == "agent_protocol_error"


@pytest.mark.asyncio
async def test_agent_client_rejects_reused_input_call_id():
    output = agent_output(
        text="done",
        appended=[assistant(None, [call("c1")]), tool("c1"), assistant("done")],
    )
    with pytest.raises(ServiceError) as exc_info:
        await AgentClient(Recorder(output)).execute(agent_history(), None)
    assert exc_info.value.code == "agent_protocol_error"


@pytest.mark.asyncio
async def test_agent_client_accepts_fresh_call_ids():
    output = agent_output(
        text="done",
        appended=[assistant(None, [call("c2")]), tool("c2"), assistant("done")],
    )
    assert await AgentClient(Recorder(output)).execute(agent_history(), None) == output


@pytest.mark.parametrize("role", ["user", "tool", "system", "invalid"])
@pytest.mark.asyncio
async def test_model_client_rejects_wrong_message_role(role):
    message = {"role": role, "content": "done", "tool_calls": []}
    with pytest.raises(ServiceError) as exc_info:
        await ModelClient(Recorder(model_output(message, "stop"))).complete(
            model_history(), [spec()], 512, None
        )
    assert exc_info.value.code == "model_protocol_error"
