import pytest

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_sdk import (
    AssistantClient,
    AssistantContextClient,
    validate_collect_input,
    validate_collect_output,
    validate_handoff,
    validate_history_input,
    validate_history_output,
    validate_input_view,
    validate_submit_input,
    validate_submit_output,
    validate_turn_id_input,
    validate_turn_state,
    validate_turn_view,
)

CTX = CallContext(run_id="r1", call_id="c1", parent_call_id=None)

TARGET = {"route": "fixture", "destination": "owner"}
INTENT_SHA256 = "a" * 64


def submit_input(**overrides):
    payload = {
        "input_id": "i1",
        "text": "Проверь релиз nimbus-web: успешен ли deploy-prod?",
        "source_ref": "fixture:input:i1",
        "reply_to": dict(TARGET),
    }
    payload.update(overrides)
    return payload


def submit_output(**overrides):
    payload = {"input_id": "i1", "turn_id": "t1", "state": "queued"}
    payload.update(overrides)
    return payload


def receipt(**overrides):
    item = {
        "message_id": "t1:reply",
        "handoff": "accepted",
        "channel": "not_observed",
        "intent_sha256": INTENT_SHA256,
        "receipt_ref": "fixture:t1:reply",
    }
    item.update(overrides)
    return item


def turn_view(**overrides):
    view = {
        "turn_id": "t1",
        "state": "answered",
        "input_id": "i1",
        "cancel_requested": False,
        "reply_id": "t1:reply",
        "text": "deploy-prod завершился с ошибкой; прод отвечает 502; отката не было.",
        "handoff": "accepted",
        "receipt": receipt(),
        "error": None,
        "delivery_error": None,
    }
    view.update(overrides)
    return view


def input_view(**overrides):
    view = {
        "seq": 1,
        "input_id": "i1",
        "text": "Проверь релиз nimbus-web: успешен ли deploy-prod?",
        "source_ref": "fixture:input:i1",
        "reply_to": dict(TARGET),
        "turn_id": "t1",
    }
    view.update(overrides)
    return view


def history_output(**overrides):
    payload = {
        "inputs": [input_view()],
        "turns": [turn_view()],
        "next_before_input_seq": None,
    }
    payload.update(overrides)
    return payload


def caller(outcome, calls):
    async def invoke(payload, context):
        calls.append((payload, context))
        return outcome

    return invoke


def test_submit_input_accepted():
    payload = submit_input()
    assert validate_submit_input(payload, "input") == payload


def test_submit_input_values_not_trimmed():
    result = validate_submit_input(submit_input(text=" вопрос "), "input")
    assert result["text"] == " вопрос "


@pytest.mark.parametrize("field", ["input_id", "text", "source_ref"])
def test_submit_input_blank_strings_rejected(field):
    with pytest.raises(ConfigError, match=f"{field} должен быть непустой строкой"):
        validate_submit_input(submit_input(**{field: "  "}), "input")


def test_submit_input_requires_target():
    with pytest.raises(ConfigError, match="reply_to должен быть объектом"):
        validate_submit_input(submit_input(reply_to="fixture"), "input")
    with pytest.raises(ConfigError, match="reply_to.route"):
        validate_submit_input(
            submit_input(reply_to={"route": "  ", "destination": "owner"}), "input"
        )


def test_submit_input_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_submit_input({**submit_input(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_submit_input({"input_id": "i1", "text": "текст"}, "input")


def test_submit_output_accepted_and_enum_checked():
    payload = submit_output(state="queued")
    assert validate_submit_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="state должен быть одним из"):
        validate_submit_output(submit_output(state="pending"), "output")
    with pytest.raises(ConfigError, match="state должен быть одним из"):
        validate_submit_output(submit_output(state=5), "output")


def test_turn_id_input():
    assert validate_turn_id_input({"turn_id": "t1"}, "input") == {"turn_id": "t1"}
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_turn_id_input({"turn_id": "t1", "state": "queued"}, "input")
    with pytest.raises(ConfigError, match="непустой строкой"):
        validate_turn_id_input({"turn_id": "  "}, "input")


def test_turn_states_enum():
    for state in (
        "queued",
        "running",
        "answered",
        "failed",
        "cancelled",
        "interrupted",
    ):
        assert validate_turn_state(state, "state") == state
    for state in ("pending", "done", "", 5, True):
        with pytest.raises(ConfigError, match="state должен быть одним из"):
            validate_turn_state(state, "state")


def test_handoffs_enum():
    for handoff in ("none", "pending", "offering", "accepted", "rejected", "unknown"):
        assert validate_handoff(handoff, "handoff") == handoff
    for handoff in ("queued", "open", "", 5):
        with pytest.raises(ConfigError, match="handoff должен быть одним из"):
            validate_handoff(handoff, "handoff")


def test_turn_view_accepted():
    view = turn_view(
        state="queued", reply_id=None, text=None, handoff="none", receipt=None
    )
    assert validate_turn_view(view, "view") == view


def test_turn_view_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_turn_view({**turn_view(), "extra": 1}, "view")
    incomplete = turn_view()
    del incomplete["delivery_error"]
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_turn_view(incomplete, "view")


@pytest.mark.parametrize(
    "overrides",
    [
        {"cancel_requested": 1},
        {"cancel_requested": "false"},
        {"reply_id": 5},
        {"text": 5},
        {"error": "boom"},
        {"delivery_error": []},
        {"receipt": {"message_id": "m1"}},
        {"receipt": receipt(intent_sha256="A" * 64)},
    ],
)
def test_bad_turn_view_fields_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_turn_view(turn_view(**overrides), "view")


def test_turn_view_failed_with_error_object():
    view = turn_view(
        state="failed",
        reply_id=None,
        text=None,
        handoff="none",
        receipt=None,
        error={
            "code": "assistant_context_error",
            "message": "сборка не удалась",
            "details": {},
        },
    )
    assert validate_turn_view(view, "view") == view


def test_input_view_accepted():
    view = input_view()
    assert validate_input_view(view, "view") == view


@pytest.mark.parametrize("seq", [True, 0, -1, "1", 1.5, None])
def test_input_view_seq_requires_positive_int(seq):
    with pytest.raises(ConfigError, match="seq"):
        validate_input_view(input_view(seq=seq), "view")


def test_input_view_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_input_view({**input_view(), "extra": 1}, "view")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_input_view({"seq": 1, "input_id": "i1"}, "view")


def test_history_input_accepted():
    assert validate_history_input({"before_input_seq": None, "limit": 1}, "input") == {
        "before_input_seq": None,
        "limit": 1,
    }
    assert validate_history_input({"before_input_seq": 5, "limit": 100}, "input") == {
        "before_input_seq": 5,
        "limit": 100,
    }


@pytest.mark.parametrize("before", [True, 0, -1, "5", 1.5])
def test_history_input_before_requires_positive_int(before):
    with pytest.raises(ConfigError, match="before_input_seq"):
        validate_history_input({"before_input_seq": before, "limit": 10}, "input")


@pytest.mark.parametrize("limit", [True, 0, 101, -1, "10", 1.5, None])
def test_history_input_limit_requires_int_1_to_100(limit):
    with pytest.raises(ConfigError):
        validate_history_input({"before_input_seq": None, "limit": limit}, "input")


def test_history_input_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_history_input(
            {"before_input_seq": None, "limit": 10, "extra": 1}, "input"
        )
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_history_input({"limit": 10}, "input")


def test_history_output_accepted():
    payload = history_output(next_before_input_seq=1)
    assert validate_history_output(payload, "output") == payload


def test_history_output_empty_page_accepted():
    payload = history_output(inputs=[], turns=[])
    assert validate_history_output(payload, "output") == payload


def test_history_output_next_requires_positive_int_or_null():
    with pytest.raises(ConfigError, match="next_before_input_seq"):
        validate_history_output(history_output(next_before_input_seq=0), "output")
    with pytest.raises(ConfigError, match="next_before_input_seq"):
        validate_history_output(history_output(next_before_input_seq=True), "output")


def test_history_output_lists_and_unknown_fields():
    with pytest.raises(ConfigError, match="turns должен быть массивом"):
        validate_history_output(history_output(turns=turn_view()), "output")
    with pytest.raises(ConfigError, match="inputs"):
        validate_history_output(history_output(inputs=[input_view(seq=0)]), "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_history_output({**history_output(), "extra": 1}, "output")


def test_collect_input_accepted():
    payload = {"query": "релиз nimbus-web", "max_chars": 4000}
    assert validate_collect_input(payload, "input") == payload
    result = validate_collect_input({"query": " запрос ", "max_chars": 1}, "input")
    assert result["query"] == " запрос "


@pytest.mark.parametrize("max_chars", [True, 0, -1, "4000", 1.5, None])
def test_collect_input_max_chars_requires_positive_int(max_chars):
    with pytest.raises(ConfigError):
        validate_collect_input({"query": "запрос", "max_chars": max_chars}, "input")


def test_collect_input_query_requires_string_bang():
    with pytest.raises(ConfigError, match="query должен быть непустой строкой"):
        validate_collect_input({"query": "   ", "max_chars": 100}, "input")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_collect_input({**{"query": "q", "max_chars": 1}, "extra": 2}, "input")


def test_collect_output_accepted():
    payload = {
        "blocks": [{"source_ref": "fixture:assistant-release-rule", "text": "правило"}]
    }
    assert validate_collect_output(payload, "output") == payload


def test_collect_output_rejects_bad_blocks():
    with pytest.raises(ConfigError, match="blocks должен быть массивом"):
        validate_collect_output({"blocks": {}}, "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_collect_output(
            {"blocks": [{"source_ref": "s", "text": "t", "extra": 1}]}, "output"
        )
    with pytest.raises(ConfigError, match="source_ref"):
        validate_collect_output(
            {"blocks": [{"source_ref": " ", "text": "t"}]}, "output"
        )
    with pytest.raises(ConfigError, match="text"):
        validate_collect_output({"blocks": [{"source_ref": "s", "text": ""}]}, "output")
    with pytest.raises(ConfigError, match="должен быть объектом"):
        validate_collect_output({"blocks": ["блок"]}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_collect_output({"blocks": [{"source_ref": "s"}]}, "output")


@pytest.mark.asyncio
async def test_assistant_client_sends_exact_payload_and_context():
    calls = []
    outcome = submit_output()
    client = AssistantClient(caller(outcome, calls))
    payload = submit_input()
    result = await client.submit(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == outcome


@pytest.mark.asyncio
async def test_assistant_client_service_methods_validate_output():
    outcomes = iter(
        [
            turn_view(),
            {"turn_id": "t1", "state": "cancelled", "cancel_requested": True},
            history_output(),
            {"turn_id": "t1", "state": "running"},
        ]
    )

    async def invoke(payload, context):
        return next(outcomes)

    client = AssistantClient(invoke)
    assert await client.get({"turn_id": "t1"}, CTX) == turn_view()
    cancelled = await client.cancel({"turn_id": "t1"}, None)
    assert cancelled["cancel_requested"] is True
    assert (
        await client.history({"before_input_seq": None, "limit": 10}, None)
        == history_output()
    )
    assert await client.process({"turn_id": "t1"}, None) == {
        "turn_id": "t1",
        "state": "running",
    }


@pytest.mark.asyncio
async def test_assistant_client_bad_input_skips_caller():
    calls = []
    client = AssistantClient(caller(submit_output(), calls))
    for payload in (
        {},
        submit_input(input_id=" "),
        submit_input(text=""),
        submit_input(source_ref=None),
        submit_input(reply_to={}),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.submit(payload, None)
        assert exc_info.value.code == "bad_request"
    for payload in ({"turn_id": ""}, {}, {"turn_id": "t1", "state": "queued"}):
        with pytest.raises(ServiceError):
            await client.get(payload, None)
    for payload in (
        {"before_input_seq": 0, "limit": 10},
        {"before_input_seq": None, "limit": 0},
    ):
        with pytest.raises(ServiceError):
            await client.history(payload, None)
    with pytest.raises(ServiceError):
        await client.process({"turn_id": " "}, None)
    assert calls == []


@pytest.mark.asyncio
async def test_assistant_client_rejects_bad_output():
    calls = []
    cases = [
        (submit_output(state="pending"), "submit", submit_input()),
        (turn_view(handoff="done"), "get", {"turn_id": "t1"}),
        ({"turn_id": "t1", "state": "cancelled"}, "cancel", {"turn_id": "t1"}),
        (
            history_output(next_before_input_seq=0),
            "history",
            {"before_input_seq": None, "limit": 10},
        ),
        ({"turn_id": "t1"}, "process", {"turn_id": "t1"}),
        ({"turn_id": "t1", "cancel_requested": True}, "get", {"turn_id": "t1"}),
    ]
    for outcome, method, payload in cases:
        client = AssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await getattr(client, method)(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"
    assert len(calls) == len(cases)


@pytest.mark.asyncio
async def test_assistant_context_client_sends_exact_payload():
    calls = []
    outcome = {
        "blocks": [{"source_ref": "fixture:assistant-release-rule", "text": "правило"}]
    }
    client = AssistantContextClient(caller(outcome, calls))
    payload = {"query": "релиз", "max_chars": 4000}
    result = await client.collect(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == outcome


@pytest.mark.asyncio
async def test_assistant_context_client_bad_input_and_output():
    calls = []
    client = AssistantContextClient(caller({"blocks": "нет"}, calls))
    with pytest.raises(ServiceError) as exc_info:
        await client.collect({"query": " ", "max_chars": 100}, None)
    assert exc_info.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc_info:
        await client.collect({"query": "релиз", "max_chars": 4000}, None)
    assert exc_info.value.code == "assistant_protocol_error"
    assert len(calls) == 1
