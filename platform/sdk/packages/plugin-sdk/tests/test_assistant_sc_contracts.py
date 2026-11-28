import pytest

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_sdk import (
    ScopedAssistantClient,
    ScopedAssistantContextClient,
    validate_admission_receipt,
    validate_conversation_ref,
    validate_ensure_input,
    validate_ensure_output,
    validate_sc_cancel_output,
    validate_sc_collect_input,
    validate_sc_collect_output,
    validate_sc_history_input,
    validate_sc_history_output,
    validate_sc_input_view,
    validate_sc_process_output,
    validate_sc_submit_input,
    validate_sc_turn_id_input,
    validate_sc_turn_view,
)

CTX = CallContext(run_id="r1", call_id="c1", parent_call_id=None)

TARGET = {"route": "fixture", "destination": "owner"}
HEX64 = "a" * 64


def conversation_ref(**overrides):
    ref = {"provider_instance_id": "assistant-1", "conversation_id": "a"}
    ref.update(overrides)
    return ref


def ensure_output(**overrides):
    payload = {"conversation_ref": conversation_ref()}
    payload.update(overrides)
    return payload


def submit_input(**overrides):
    payload = {
        "conversation_id": "a",
        "input_id": "i1",
        "text": "Задача a1.",
        "source_ref": "fixture:a:i1",
        "reply_to": dict(TARGET),
        "mode": "queued",
    }
    payload.update(overrides)
    return payload


def receipt(**overrides):
    item = {
        "conversation_id": "a",
        "input_id": "i1",
        "turn_id": "t1",
        "accepted_seq": 1,
        "requested_mode": "queued",
        "effective_mode": "queued",
        "target_turn_id": None,
        "result": "queued",
    }
    item.update(overrides)
    return item


def turn_view(**overrides):
    view = {
        "turn_id": "t1",
        "state": "answered",
        "input_id": "i1",
        "cancel_requested": False,
        "reply_id": "assistant-1:a:t1:reply",
        "text": "Ответ a1.",
        "handoff": "accepted",
        "receipt": {
            "message_id": "assistant-1:a:t1:reply",
            "handoff": "accepted",
            "channel": "not_observed",
            "intent_sha256": HEX64,
            "receipt_ref": "assistant-1:a:t1:reply",
        },
        "error": None,
        "delivery_error": None,
        "conversation_id": "a",
        "accepted_seq": 1,
        "execution_seq": 1,
        "requested_mode": "queued",
        "effective_mode": "queued",
        "target_turn_id": None,
        "context_revision": 1,
        "context_basis_sha256": HEX64,
        "prepared_sha256": HEX64,
    }
    view.update(overrides)
    return view


def input_view(**overrides):
    view = {
        "seq": 1,
        "input_id": "i1",
        "text": "Задача a1.",
        "source_ref": "fixture:a:i1",
        "reply_to": dict(TARGET),
        "turn_id": "t1",
        "conversation_id": "a",
    }
    view.update(overrides)
    return view


def turn_id_input(**overrides):
    payload = {"conversation_id": "a", "turn_id": "t1"}
    payload.update(overrides)
    return payload


def cancel_output(**overrides):
    payload = {
        "conversation_id": "a",
        "turn_id": "t1",
        "state": "running",
        "cancel_requested": True,
    }
    payload.update(overrides)
    return payload


def history_input(**overrides):
    payload = {"conversation_id": "a", "before_input_seq": None, "limit": 10}
    payload.update(overrides)
    return payload


def history_output(**overrides):
    payload = {
        "conversation_id": "a",
        "inputs": [input_view()],
        "turns": [turn_view()],
        "next_before_input_seq": None,
    }
    payload.update(overrides)
    return payload


def process_output(**overrides):
    payload = {"conversation_id": "a", "turn_id": "t1", "state": "running"}
    payload.update(overrides)
    return payload


def collect_input(**overrides):
    payload = {
        "conversation_ref": conversation_ref(),
        "turn_id": "t1",
        "query": "релиз nimbus-web",
        "max_chars": 4000,
    }
    payload.update(overrides)
    return payload


def collect_output(**overrides):
    payload = {
        "blocks": [{"source_ref": "fixture:scope:a", "text": "Правило разговора a."}]
    }
    payload.update(overrides)
    return payload


def caller(outcome, calls):
    async def invoke(payload, context):
        calls.append((payload, context))
        return outcome

    return invoke


@pytest.mark.parametrize(
    "value",
    ["a", "ab-c_d", "0", "a" * 64, "a1_b2-c3"],
)
def test_conversation_ref_id_accepted(value):
    assert validate_conversation_ref(
        conversation_ref(conversation_id=value), "ref"
    ) == (conversation_ref(conversation_id=value))


@pytest.mark.parametrize(
    "value",
    ["", "A", "-a", "_a", "a b", "a" * 65, "a.1", "привет", 5, True, None, ["a"]],
)
def test_conversation_ref_bad_id_rejected(value):
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_conversation_ref(conversation_ref(conversation_id=value), "ref")


def test_conversation_ref_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_conversation_ref({**conversation_ref(), "extra": 1}, "ref")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_conversation_ref({"conversation_id": "a"}, "ref")


def test_conversation_ref_provider_instance_id_requires_string():
    with pytest.raises(ConfigError, match="provider_instance_id"):
        validate_conversation_ref(conversation_ref(provider_instance_id=5), "ref")
    with pytest.raises(ConfigError, match="provider_instance_id"):
        validate_conversation_ref(conversation_ref(provider_instance_id=" "), "ref")


def test_ensure_input_accepted():
    assert validate_ensure_input({"conversation_id": "a"}, "input") == {
        "conversation_id": "a"
    }
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_ensure_input({"conversation_id": "a", "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_ensure_input({}, "input")
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_ensure_input({"conversation_id": "Main"}, "input")


def test_ensure_output_accepted():
    payload = ensure_output()
    assert validate_ensure_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_ensure_output({**ensure_output(), "extra": 1}, "output")
    with pytest.raises(ConfigError, match="conversation_ref должен быть объектом"):
        validate_ensure_output({"conversation_ref": "a"}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_ensure_output(
            {"conversation_ref": {"provider_instance_id": "p"}}, "output"
        )


def test_submit_queued_accepted_and_target_absent():
    payload = submit_input()
    assert validate_sc_submit_input(payload, "input") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_submit_input({**submit_input(), "target_turn_id": None}, "input")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_submit_input({**submit_input(), "target_turn_id": "t0"}, "input")


def test_submit_interrupt_accepted():
    payload = submit_input(mode="interrupt", target_turn_id="t0")
    assert validate_sc_submit_input(payload, "input") == payload


def test_submit_interrupt_requires_target_turn_id():
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_submit_input(submit_input(mode="interrupt"), "input")
    with pytest.raises(ConfigError, match="target_turn_id"):
        validate_sc_submit_input(
            submit_input(mode="interrupt", target_turn_id=None), "input"
        )
    with pytest.raises(ConfigError, match="target_turn_id"):
        validate_sc_submit_input(
            submit_input(mode="interrupt", target_turn_id="  "), "input"
        )


@pytest.mark.parametrize("mode", ["stream", "", "QUEUED", 5, True, None])
def test_submit_mode_union(mode):
    with pytest.raises(ConfigError, match="mode"):
        validate_sc_submit_input(submit_input(mode=mode), "input")
    with pytest.raises(ConfigError, match="mode"):
        validate_sc_submit_input({}, "input")


@pytest.mark.parametrize("field", ["input_id", "text", "source_ref"])
def test_submit_blank_strings_rejected(field):
    with pytest.raises(ConfigError, match=f"{field} должен быть непустой строкой"):
        validate_sc_submit_input(submit_input(**{field: "  "}), "input")


def test_submit_conversation_id_requires_id():
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_sc_submit_input(submit_input(conversation_id="A1"), "input")


def test_submit_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_submit_input({**submit_input(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_submit_input({"conversation_id": "a", "mode": "queued"}, "input")


def test_submit_values_not_trimmed():
    result = validate_sc_submit_input(submit_input(text=" вопрос "), "input")
    assert result["text"] == " вопрос "


def test_admission_receipt_accepted():
    payload = receipt()
    assert validate_admission_receipt(payload, "output") == payload
    interrupt_receipt = receipt(
        requested_mode="interrupt",
        effective_mode="interrupt",
        target_turn_id="t0",
        result="interrupt_requested",
    )
    assert validate_admission_receipt(interrupt_receipt, "output") == interrupt_receipt
    fallback = receipt(
        requested_mode="interrupt",
        effective_mode="queued",
        target_turn_id="t0",
        result="target_finished",
    )
    assert validate_admission_receipt(fallback, "output") == fallback


@pytest.mark.parametrize("accepted_seq", [True, False, 0, -1, "1", 1.5, None])
def test_admission_receipt_accepted_seq_requires_positive_int(accepted_seq):
    with pytest.raises(ConfigError, match="accepted_seq"):
        validate_admission_receipt(receipt(accepted_seq=accepted_seq), "output")


@pytest.mark.parametrize("result", ["stream", "queued ", "", 5, True, None])
def test_admission_receipt_result_union(result):
    with pytest.raises(ConfigError, match="result"):
        validate_admission_receipt(receipt(result=result), "output")


@pytest.mark.parametrize("field", ["requested_mode", "effective_mode"])
def test_admission_receipt_mode_union(field):
    with pytest.raises(ConfigError, match=field):
        validate_admission_receipt(receipt(**{field: "stream"}), "output")


@pytest.mark.parametrize("target_turn_id", [5, ["t0"], {}])
def test_admission_receipt_target_turn_id_string_or_null(target_turn_id):
    with pytest.raises(ConfigError, match="target_turn_id"):
        validate_admission_receipt(receipt(target_turn_id=target_turn_id), "output")


def test_admission_receipt_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_admission_receipt({**receipt(), "state": "queued"}, "output")
    incomplete = receipt()
    del incomplete["result"]
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_admission_receipt(incomplete, "output")


def test_sc_turn_id_input_accepted():
    assert validate_sc_turn_id_input(turn_id_input(), "input") == turn_id_input()
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_turn_id_input({**turn_id_input(), "state": "queued"}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_turn_id_input({"turn_id": "t1"}, "input")
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_sc_turn_id_input(turn_id_input(conversation_id=""), "input")
    with pytest.raises(ConfigError, match="turn_id"):
        validate_sc_turn_id_input(turn_id_input(turn_id="  "), "input")


def test_sc_turn_view_accepted():
    view = turn_view()
    assert validate_sc_turn_view(view, "view") == view


def test_sc_turn_view_queued_nulls_accepted():
    view = turn_view(
        state="queued",
        reply_id=None,
        text=None,
        handoff="none",
        receipt=None,
        execution_seq=None,
        context_revision=None,
        context_basis_sha256=None,
        prepared_sha256=None,
    )
    assert validate_sc_turn_view(view, "view") == view


def test_sc_turn_view_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_turn_view({**turn_view(), "extra": 1}, "view")
    incomplete = turn_view()
    del incomplete["conversation_id"]
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_turn_view(incomplete, "view")


@pytest.mark.parametrize(
    "overrides",
    [
        {"accepted_seq": 0},
        {"accepted_seq": -1},
        {"accepted_seq": True},
        {"accepted_seq": "1"},
        {"execution_seq": 0},
        {"execution_seq": True},
        {"context_revision": -1},
        {"context_revision": True},
        {"context_basis_sha256": "A" * 64},
        {"context_basis_sha256": "a" * 63},
        {"prepared_sha256": "g" * 64},
        {"requested_mode": "stream"},
        {"effective_mode": 5},
        {"target_turn_id": 5},
        {"conversation_id": "Main"},
        {"cancel_requested": 1},
        {"receipt": {"message_id": "m1"}},
    ],
)
def test_bad_sc_turn_view_fields_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_sc_turn_view(turn_view(**overrides), "view")


@pytest.mark.parametrize(
    "overrides",
    [
        {"execution_seq": 2},
        {"context_revision": 0},
        {"context_revision": 4},
        {"context_basis_sha256": None},
        {"prepared_sha256": None},
        {"target_turn_id": "t0"},
    ],
)
def test_sc_turn_view_nullable_and_nonnegative_variants_accepted(overrides):
    view = turn_view(**overrides)
    assert validate_sc_turn_view(view, "view") == view


def test_sc_input_view_accepted():
    view = input_view()
    assert validate_sc_input_view(view, "view") == view


@pytest.mark.parametrize("seq", [True, 0, -1, "1", 1.5, None])
def test_sc_input_view_seq_requires_positive_int(seq):
    with pytest.raises(ConfigError, match="seq"):
        validate_sc_input_view(input_view(seq=seq), "view")


def test_sc_input_view_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_input_view({**input_view(), "extra": 1}, "view")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_input_view(
            {
                key: value
                for key, value in input_view().items()
                if key != "conversation_id"
            },
            "view",
        )
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_sc_input_view(input_view(conversation_id="B"), "view")


def test_sc_cancel_output_accepted():
    payload = cancel_output()
    assert validate_sc_cancel_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_cancel_output({**cancel_output(), "extra": 1}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_cancel_output({"conversation_id": "a", "turn_id": "t1"}, "output")
    with pytest.raises(ConfigError, match="cancel_requested должен быть булевым"):
        validate_sc_cancel_output(cancel_output(cancel_requested=1), "output")
    with pytest.raises(ConfigError, match="state"):
        validate_sc_cancel_output(cancel_output(state="pending"), "output")


def test_sc_history_input_accepted():
    assert validate_sc_history_input(history_input(), "input") == history_input()
    assert validate_sc_history_input(history_input(before_input_seq=5), "input") == (
        history_input(before_input_seq=5)
    )
    assert validate_sc_history_input(history_input(limit=1), "input") == history_input(
        limit=1
    )
    assert validate_sc_history_input(
        history_input(limit=100), "input"
    ) == history_input(limit=100)


@pytest.mark.parametrize("before", [True, 0, -1, "5", 1.5])
def test_sc_history_input_before_requires_positive_int(before):
    with pytest.raises(ConfigError, match="before_input_seq"):
        validate_sc_history_input(history_input(before_input_seq=before), "input")


@pytest.mark.parametrize("limit", [True, 0, 101, -1, "10", 1.5, None])
def test_sc_history_input_limit_requires_int_1_to_100(limit):
    with pytest.raises(ConfigError):
        validate_sc_history_input(history_input(limit=limit), "input")


def test_sc_history_input_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_history_input({**history_input(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_history_input({"limit": 10}, "input")
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_sc_history_input(history_input(conversation_id="A"), "input")


def test_sc_history_output_accepted():
    payload = history_output(next_before_input_seq=1)
    assert validate_sc_history_output(payload, "output") == payload


def test_sc_history_output_empty_page_accepted():
    payload = history_output(inputs=[], turns=[])
    assert validate_sc_history_output(payload, "output") == payload


def test_sc_history_output_next_requires_positive_int_or_null():
    with pytest.raises(ConfigError, match="next_before_input_seq"):
        validate_sc_history_output(history_output(next_before_input_seq=0), "output")
    with pytest.raises(ConfigError, match="next_before_input_seq"):
        validate_sc_history_output(history_output(next_before_input_seq=True), "output")


def test_sc_history_output_lists_and_unknown_fields():
    with pytest.raises(ConfigError, match="turns должен быть массивом"):
        validate_sc_history_output(history_output(turns=turn_view()), "output")
    with pytest.raises(ConfigError, match="inputs"):
        validate_sc_history_output(history_output(inputs=[input_view(seq=0)]), "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_history_output({**history_output(), "extra": 1}, "output")


def test_sc_process_output_accepted():
    payload = process_output()
    assert validate_sc_process_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_process_output({**process_output(), "extra": 1}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_process_output({"turn_id": "t1", "state": "running"}, "output")
    with pytest.raises(ConfigError, match="state"):
        validate_sc_process_output(process_output(state="done"), "output")
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_sc_process_output(process_output(conversation_id="B!"), "output")


def test_sc_collect_input_accepted():
    payload = collect_input()
    assert validate_sc_collect_input(payload, "input") == payload
    result = validate_sc_collect_input(collect_input(query=" запрос "), "input")
    assert result["query"] == " запрос "


def test_sc_collect_input_requires_conversation_ref():
    with pytest.raises(ConfigError, match="conversation_ref"):
        validate_sc_collect_input(collect_input(conversation_ref="a"), "input")
    with pytest.raises(ConfigError, match="conversation_ref"):
        validate_sc_collect_input(
            collect_input(conversation_ref={"provider_instance_id": "assistant-1"}),
            "input",
        )


@pytest.mark.parametrize("max_chars", [True, 0, -1, "4000", 1.5, None])
def test_sc_collect_input_max_chars_requires_positive_int(max_chars):
    with pytest.raises(ConfigError, match="max_chars"):
        validate_sc_collect_input(collect_input(max_chars=max_chars), "input")


def test_sc_collect_input_turn_id_and_unknown_fields():
    with pytest.raises(ConfigError, match="turn_id"):
        validate_sc_collect_input(collect_input(turn_id=" "), "input")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_collect_input({**collect_input(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_sc_collect_input({"query": "q", "max_chars": 1}, "input")


def test_sc_collect_output_same_shape_as_unscoped():
    payload = collect_output()
    assert validate_sc_collect_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_sc_collect_output(
            {"blocks": [{"source_ref": "s", "text": "t", "extra": 1}]}, "output"
        )
    with pytest.raises(ConfigError, match="blocks должен быть массивом"):
        validate_sc_collect_output({"blocks": "нет"}, "output")


@pytest.mark.asyncio
async def test_scoped_client_ensure_sends_exact_payload_and_context():
    calls = []
    outcome = ensure_output()
    client = ScopedAssistantClient(caller(outcome, calls))
    payload = {"conversation_id": "a"}
    result = await client.ensure(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == outcome


@pytest.mark.asyncio
async def test_scoped_client_service_methods_validate_output():
    outcomes = iter(
        [
            receipt(),
            turn_view(),
            cancel_output(),
            history_output(),
            process_output(),
        ]
    )

    async def invoke(payload, context):
        return next(outcomes)

    client = ScopedAssistantClient(invoke)
    assert await client.submit(submit_input(), CTX) == receipt()
    assert await client.get(turn_id_input(), None) == turn_view()
    cancelled = await client.cancel(turn_id_input(), None)
    assert cancelled["cancel_requested"] is True
    assert await client.history(history_input(), None) == history_output()
    assert await client.process(turn_id_input(), None) == process_output()


@pytest.mark.asyncio
async def test_scoped_client_bad_input_skips_caller():
    calls = []
    client = ScopedAssistantClient(caller(receipt(), calls))
    for payload in (
        {},
        submit_input(conversation_id="A1"),
        submit_input(mode="interrupt"),
        submit_input(mode="queued", target_turn_id="t0"),
        submit_input(text=""),
        submit_input(reply_to={}),
        submit_input(accepted_seq=1),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.submit(payload, None)
        assert exc_info.value.code == "bad_request"
    for payload in (
        {},
        turn_id_input(conversation_id="A"),
        turn_id_input(turn_id=""),
        {"conversation_id": "a", "turn_id": "t1", "state": "queued"},
    ):
        with pytest.raises(ServiceError):
            await client.get(payload, None)
    for payload in (
        history_input(before_input_seq=0),
        history_input(limit=0),
        history_input(conversation_id=""),
    ):
        with pytest.raises(ServiceError):
            await client.history(payload, None)
    with pytest.raises(ServiceError):
        await client.process(turn_id_input(turn_id=" "), None)
    with pytest.raises(ServiceError):
        await client.ensure({"conversation_id": "B!"}, None)
    assert calls == []


@pytest.mark.asyncio
async def test_scoped_client_rejects_bad_output():
    cases = [
        (receipt(accepted_seq=0), "submit", submit_input()),
        (turn_view(handoff="done"), "get", turn_id_input()),
        ({"conversation_id": "a", "turn_id": "t1"}, "cancel", turn_id_input()),
        (
            history_output(next_before_input_seq=0),
            "history",
            history_input(),
        ),
        ({"turn_id": "t1", "state": "running"}, "process", turn_id_input()),
        (
            {"conversation_ref": {"provider_instance_id": "p"}},
            "ensure",
            {"conversation_id": "a"},
        ),
    ]
    for outcome, method, payload in cases:
        calls = []
        client = ScopedAssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await getattr(client, method)(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_submit_correlates_conversation_and_input():
    for outcome in (
        receipt(conversation_id="b"),
        receipt(input_id="i2"),
    ):
        calls = []
        client = ScopedAssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.submit(submit_input(), None)
        assert exc_info.value.code == "assistant_protocol_error"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_get_correlates_scope_and_turn():
    for outcome in (
        turn_view(conversation_id="b"),
        turn_view(turn_id="t2"),
    ):
        calls = []
        client = ScopedAssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.get(turn_id_input(), None)
        assert exc_info.value.code == "assistant_protocol_error"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_cancel_correlates_scope_and_turn():
    for outcome in (
        cancel_output(conversation_id="b"),
        cancel_output(turn_id="t2"),
    ):
        calls = []
        client = ScopedAssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.cancel(turn_id_input(), None)
        assert exc_info.value.code == "assistant_protocol_error"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_process_correlates_scope_and_turn():
    for outcome in (
        process_output(conversation_id="b"),
        process_output(turn_id="t2"),
    ):
        calls = []
        client = ScopedAssistantClient(caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.process(turn_id_input(), None)
        assert exc_info.value.code == "assistant_protocol_error"
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_history_correlates_scope():
    calls = []
    client = ScopedAssistantClient(caller(history_output(conversation_id="b"), calls))
    with pytest.raises(ServiceError) as exc_info:
        await client.history(history_input(), None)
    assert exc_info.value.code == "assistant_protocol_error"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_client_ensure_correlates_conversation():
    calls = []
    client = ScopedAssistantClient(
        caller(
            ensure_output(conversation_ref=conversation_ref(conversation_id="b")), calls
        )
    )
    with pytest.raises(ServiceError) as exc_info:
        await client.ensure({"conversation_id": "a"}, None)
    assert exc_info.value.code == "assistant_protocol_error"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_scoped_context_client_sends_exact_payload_and_context():
    calls = []
    outcome = collect_output()
    client = ScopedAssistantContextClient(caller(outcome, calls))
    payload = collect_input()
    result = await client.collect(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == outcome


@pytest.mark.asyncio
async def test_scoped_context_client_bad_input_and_output():
    calls = []
    client = ScopedAssistantContextClient(caller({"blocks": "нет"}, calls))
    with pytest.raises(ServiceError) as exc_info:
        await client.collect(collect_input(query=" "), None)
    assert exc_info.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc_info:
        await client.collect(collect_input(), None)
    assert exc_info.value.code == "assistant_protocol_error"
    assert len(calls) == 1
