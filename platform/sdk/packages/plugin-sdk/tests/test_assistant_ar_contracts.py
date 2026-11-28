import copy
import hashlib

import pytest

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import (
    ARAssistantClient,
    AgentV1Client,
    ToolsV1Client,
    WorkClient,
    build_model_payload,
    event_id_from_ref,
    event_sha256,
    validate_admission_key,
    validate_assistant_return,
    validate_conversation_origin,
    validate_context_snapshot,
    validate_entry_trigger,
    validate_entry_view,
    validate_event_id,
    validate_event_payload,
    validate_event_receipt,
    validate_execute_v1_input,
    validate_fixture_status_output,
    validate_history_v2_input,
    validate_history_v2_output,
    validate_launch_snapshot,
    validate_model_payload,
    validate_origin_read_input,
    validate_origin_read_output,
    validate_publication,
    validate_publication_receipt,
    validate_result_get_input,
    validate_result_get_output,
    validate_session_ref,
    validate_work_accept_input,
    validate_work_admission,
    validate_work_lookup_input,
    validate_work_lookup_output,
    validate_work_ref,
    validate_work_result_read_input,
    validate_work_result_read_output,
    validate_work_result_read_output_v0,
    validate_ws_proposal_origin,
)
from serafima_plugin_sdk.contracts.tools import validate_call_v1_input
from serafima_plugin_sdk.contracts.tools import validate_list_v1_input

CTX = CallContext(run_id="r1", call_id="c1", parent_call_id=None)

HEX64 = "a" * 64
TEXT_SHA = "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b"
GOAL = "Проверить README, без изменений."
TEXT = "Отчёт:\nПроверка 🧪 завершена."
REPLY_TO = {"route": "fixture", "destination": "owner_a"}
KEY = {"issuer_instance_id": "tools_report", "launch_id": HEX64}
WORK_REF = {"provider_instance_id": "work_ar", "work_id": "work_1"}
RESULT_REF = {"work_ref": WORK_REF, "result_id": "result_1", "sha256": TEXT_SHA}
CONV_REF = {"provider_instance_id": "assistant_a", "conversation_id": "a"}
EVENT_ID = "work_ar:work_1:result_1"


def admission_key(**overrides):
    key = dict(KEY)
    key.update(overrides)
    return key


def work_ref(**overrides):
    ref = dict(WORK_REF)
    ref.update(overrides)
    return ref


def result_ref(**overrides):
    ref = copy.deepcopy(RESULT_REF)
    ref.update(overrides)
    return ref


def conversation_ref(**overrides):
    ref = dict(CONV_REF)
    ref.update(overrides)
    return ref


def context_snapshot(**overrides):
    snapshot = {
        "project_ref": None,
        "project_resource_revision": None,
        "context_text": "",
        "resource_refs": [{"uri": "repo://fixture-repo", "revision": "a" * 40}],
    }
    snapshot.update(overrides)
    return snapshot


def launch_snapshot(**overrides):
    snapshot = {
        "launch_id": HEX64,
        "origin": None,
        "goal": GOAL,
        "context_snapshot": context_snapshot(),
        "result_target": None,
    }
    snapshot.update(overrides)
    return snapshot


def assistant_return(**overrides):
    item = {"conversation_ref": conversation_ref(), "reply_to": dict(REPLY_TO)}
    item.update(overrides)
    return item


def accept_input(**overrides):
    payload = {
        "key": admission_key(),
        "snapshot": launch_snapshot(),
        "assistant_return": assistant_return(),
    }
    payload.update(overrides)
    return payload


def admission(**overrides):
    payload = {"key": admission_key(), "work_ref": work_ref(), "intent_sha256": HEX64}
    payload.update(overrides)
    return payload


def lookup_output_found(**overrides):
    payload = {"status": "found", "admission": admission()}
    payload.update(overrides)
    return payload


def result_read_output(**overrides):
    payload = {
        "accepted_result_ref": result_ref(),
        "text": TEXT,
        "goal": GOAL,
        "assistant_return": None,
    }
    payload.update(overrides)
    return payload


def event_payload(**overrides):
    payload = {
        "event_id": EVENT_ID,
        "conversation_ref": conversation_ref(),
        "accepted_result_ref": result_ref(),
        "reply_to": dict(REPLY_TO),
    }
    payload.update(overrides)
    return payload


def event_receipt(**overrides):
    payload = {
        "event_id": EVENT_ID,
        "event_sha256": event_sha256(event_payload()),
        "conversation_ref": conversation_ref(),
        "accepted_result_ref": result_ref(),
        "turn_id": "t1",
        "accepted_seq": 1,
    }
    payload.update(overrides)
    return payload


def conversation_origin(**overrides):
    payload = {
        "kind": "conversation",
        "conversation_ref": conversation_ref(),
        "turn_id": "turn-01",
        "reply_to": dict(REPLY_TO),
    }
    payload.update(overrides)
    return payload


def origin_read_output(**overrides):
    payload = {
        "origin": conversation_origin(),
        "state": "answered",
        "cancel_requested": False,
    }
    payload.update(overrides)
    return payload


def model_payload(**overrides):
    payload = build_model_payload(TEXT, GOAL, result_ref())
    payload.update(overrides)
    return payload


def work_trigger(**overrides):
    trigger = {
        "source_kind": "work_result",
        "event_id": EVENT_ID,
        "accepted_result_ref": result_ref(),
        "goal": GOAL,
        "reply_to": dict(REPLY_TO),
        "text_sha256": TEXT_SHA,
        "omitted_chars": 0,
    }
    trigger.update(overrides)
    return trigger


def user_trigger(**overrides):
    trigger = {
        "source_kind": "user_input",
        "input_id": "i1",
        "text": "Задача a1.",
        "source_ref": "fixture:a:i1",
        "reply_to": dict(REPLY_TO),
    }
    trigger.update(overrides)
    return trigger


def entry_view(**overrides):
    view = {
        "turn_id": "t1",
        "state": "answered",
        "cancel_requested": False,
        "reply_id": "assistant-1:a:t1:reply",
        "text": "Ответ a1.",
        "handoff": "none",
        "receipt": None,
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
        "trigger": work_trigger(),
    }
    view.update(overrides)
    return view


def result_get_output(**overrides):
    payload = {
        "receipt": event_receipt(),
        "entry": entry_view(),
        "source": {"goal": GOAL, "text": TEXT},
        "model_payload": model_payload(),
    }
    payload.update(overrides)
    return payload


def history_v2_output(**overrides):
    payload = {
        "conversation_id": "a",
        "entries": [entry_view(trigger=user_trigger())],
        "next_before_entry_seq": None,
    }
    payload.update(overrides)
    return payload


def publication(**overrides):
    payload = {
        "publication_id": "pub1",
        "key": admission_key(),
        "work_ref": work_ref(),
        "accepted_result_ref": result_ref(),
        "result_target": {
            "session_ref": {
                "provider_instance_id": "work_ar",
                "session_id": "session1",
            },
            "conversation_ref": conversation_ref(),
        },
    }
    payload.update(overrides)
    return payload


def publication_receipt(**overrides):
    payload = {
        "publication_id": "pub1",
        "publication_sha256": HEX64,
        "session_ref": {
            "provider_instance_id": "work_ar",
            "session_id": "session1",
        },
        "accepted_result_ref": result_ref(),
    }
    payload.update(overrides)
    return payload


def sc_turn_view(**overrides):
    view = entry_view()
    del view["trigger"]
    view["input_id"] = "i1"
    view.update(overrides)
    return view


def caller(outcome, calls):
    async def invoke(payload, context):
        calls.append((payload, context))
        return outcome

    return invoke


def test_session_ref_closed_shape():
    payload = {"provider_instance_id": "work_ar", "session_id": "session1"}
    assert validate_session_ref(payload, "ref") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_session_ref({**payload, "extra": 1}, "ref")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_session_ref({"session_id": "session1"}, "ref")


def test_admission_key_boundaries():
    payload = admission_key()
    assert validate_admission_key(payload, "key") == payload
    assert validate_admission_key(
        {"issuer_instance_id": "p" * 64, "launch_id": HEX64}, "key"
    ) == {"issuer_instance_id": "p" * 64, "launch_id": HEX64}
    with pytest.raises(ConfigError, match="issuer_instance_id"):
        validate_admission_key(admission_key(issuer_instance_id="p" * 65), "key")
    with pytest.raises(ConfigError, match="launch_id"):
        validate_admission_key(admission_key(launch_id=HEX64.upper()), "key")
    with pytest.raises(ConfigError, match="launch_id"):
        validate_admission_key(admission_key(launch_id="z" * 64), "key")


def test_work_ref_and_result_ref_shapes():
    assert validate_work_ref(work_ref(), "ref") == work_ref()
    with pytest.raises(ConfigError, match="work_id"):
        validate_work_ref(work_ref(work_id="Work_1"), "ref")
    assert validate_work_ref(work_ref(work_id="a" * 64), "ref") == work_ref(
        work_id="a" * 64
    )
    with pytest.raises(ConfigError, match="work_id"):
        validate_work_ref(work_ref(work_id="a" * 65), "ref")
    assert event_id_from_ref(result_ref()) == EVENT_ID
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_work_ref({"provider_instance_id": "p", "work_id": "w", "x": 1}, "ref")


def test_context_snapshot_closed_and_limits():
    payload = context_snapshot()
    assert validate_context_snapshot(payload, "snapshot") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_context_snapshot({**payload, "extra": 1}, "snapshot")
    with pytest.raises(ConfigError, match="context_text"):
        validate_context_snapshot(context_snapshot(context_text="я" * 16001), "s")
    assert validate_context_snapshot(
        context_snapshot(context_text="я" * 16000), "s"
    ) == context_snapshot(context_text="я" * 16000)
    with pytest.raises(ConfigError, match="resource_refs"):
        validate_context_snapshot(
            context_snapshot(resource_refs=[{"uri": "u", "revision": "r"}] * 33), "s"
        )
    with pytest.raises(ConfigError, match="resource_refs\\[0\\].uri"):
        validate_context_snapshot(
            context_snapshot(resource_refs=[{"uri": "", "revision": "r"}]), "s"
        )


def test_launch_snapshot_goal_boundaries():
    payload = launch_snapshot()
    assert validate_launch_snapshot(payload, "snapshot") == payload
    assert validate_launch_snapshot(launch_snapshot(goal="я" * 8000), "s") == (
        launch_snapshot(goal="я" * 8000)
    )
    with pytest.raises(ConfigError, match="goal"):
        validate_launch_snapshot(launch_snapshot(goal="я" * 8001), "s")
    with pytest.raises(ConfigError, match="goal"):
        validate_launch_snapshot(launch_snapshot(goal="   "), "s")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_launch_snapshot({"launch_id": HEX64, "goal": GOAL}, "s")


def ws_proposal_origin(**overrides):
    origin = {
        "workspace_instance_id": "sink_a",
        "proposal_id": "proposal_a",
        "content_revision": 1,
    }
    origin.update(overrides)
    return origin


def result_target(**overrides):
    target = {
        "session_ref": {
            "provider_instance_id": "work_ar",
            "session_id": "session1",
        },
        "conversation_ref": dict(CONV_REF),
    }
    target.update(overrides)
    return target


def test_ws_proposal_origin_shape():
    origin = ws_proposal_origin()
    assert validate_ws_proposal_origin(origin, "origin") == origin
    snapshot = launch_snapshot(origin=origin, result_target=result_target())
    assert validate_launch_snapshot(snapshot, "snapshot") == snapshot
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_ws_proposal_origin({**origin, "project_id": "p1"}, "origin")
    with pytest.raises(ConfigError, match="workspace_instance_id"):
        validate_ws_proposal_origin(
            ws_proposal_origin(workspace_instance_id="sink_" + "a" * 60), "origin"
        )
    with pytest.raises(ConfigError, match="proposal_id"):
        validate_ws_proposal_origin(ws_proposal_origin(proposal_id="Proposal A"), "o")
    with pytest.raises(ConfigError, match="content_revision"):
        validate_ws_proposal_origin(ws_proposal_origin(content_revision=0), "origin")
    with pytest.raises(ConfigError, match="content_revision"):
        validate_ws_proposal_origin(ws_proposal_origin(content_revision=True), "o")
    with pytest.raises(ConfigError, match="origin"):
        validate_launch_snapshot(launch_snapshot(origin={"proposal_id": "p"}), "s")


def test_launch_snapshot_result_target_validated():
    snapshot = launch_snapshot(result_target=result_target())
    assert validate_launch_snapshot(snapshot, "snapshot") == snapshot
    with pytest.raises(ConfigError, match="session_ref"):
        validate_launch_snapshot(
            launch_snapshot(result_target={"conversation_ref": dict(CONV_REF)}), "s"
        )
    with pytest.raises(ConfigError, match="conversation_id"):
        validate_launch_snapshot(
            launch_snapshot(result_target=result_target(conversation_id=5)), "s"
        )


def lane_view(**overrides):
    lane = {"status": "none", "receipt": None, "error": None}
    lane.update(overrides)
    return lane


def status_output(**overrides):
    payload = {
        "work_ref": dict(WORK_REF),
        "admission": None,
        "accepted_result_ref": None,
        "assistant": lane_view(),
        "workspace": lane_view(),
    }
    payload.update(overrides)
    return payload


def test_fixture_status_output_validates_lanes():
    payload = status_output(
        assistant=lane_view(status="accepted", receipt=event_receipt()),
        workspace=lane_view(status="accepted", receipt=publication_receipt()),
    )
    assert validate_fixture_status_output(payload, "status") == payload
    with pytest.raises(ConfigError, match="assistant"):
        validate_fixture_status_output(status_output(assistant=None), "status")
    with pytest.raises(ConfigError, match="workspace"):
        validate_fixture_status_output(status_output(workspace={}), "status")
    with pytest.raises(ConfigError, match="assistant.status"):
        validate_fixture_status_output(
            status_output(assistant=lane_view(status="done")), "status"
        )
    with pytest.raises(ConfigError, match="accepted требует receipt"):
        validate_fixture_status_output(
            status_output(workspace=lane_view(status="accepted", receipt=None)),
            "status",
        )


def test_assistant_return_shape():
    payload = assistant_return()
    assert validate_assistant_return(payload, "value") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_assistant_return({**payload, "extra": 1}, "value")
    with pytest.raises(ConfigError, match="reply_to"):
        validate_assistant_return(assistant_return(reply_to={}), "value")


def test_work_accept_input_closed_and_nullable_assistant_return():
    payload = accept_input()
    assert validate_work_accept_input(payload, "input") == payload
    headless = accept_input(assistant_return=None)
    assert validate_work_accept_input(headless, "input") == headless
    with pytest.raises(ConfigError, match="assistant_return"):
        validate_work_accept_input(accept_input(assistant_return={}), "input")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_work_accept_input({**payload, "extra": 1}, "input")


def test_work_admission_closed_shape():
    payload = admission()
    assert validate_work_admission(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_work_admission({**payload, "status": "found"}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_work_admission({"key": KEY}, "output")


def test_work_lookup_input_and_output():
    assert validate_work_lookup_input({"key": KEY}, "input") == {"key": KEY}
    assert validate_work_lookup_output(lookup_output_found(), "output") == (
        lookup_output_found()
    )
    assert validate_work_lookup_output({"status": "not_found"}, "output") == {
        "status": "not_found"
    }
    with pytest.raises(ConfigError, match="status"):
        validate_work_lookup_output({"status": "pending"}, "output")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_work_lookup_output({**lookup_output_found(), "extra": 1}, "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_work_lookup_output({"status": "found"}, "output")


def test_work_result_read_input_closed():
    assert validate_work_result_read_input(
        {"accepted_result_ref": result_ref()}, "input"
    ) == {"accepted_result_ref": result_ref()}
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_work_result_read_input(
            {"accepted_result_ref": result_ref(), "text": TEXT}, "input"
        )


def test_work_result_read_output_hash_check():
    payload = result_read_output()
    assert validate_work_result_read_output(payload, "output") == payload
    v0 = {
        "accepted_result_ref": result_ref(),
        "text": TEXT,
    }
    assert validate_work_result_read_output_v0(v0, "output") == v0
    with pytest.raises(ConfigError, match="sha256"):
        validate_work_result_read_output(
            result_read_output(text="другой текст"), "output"
        )
    with pytest.raises(ConfigError, match="text"):
        validate_work_result_read_output(result_read_output(text="я" * 64001), "output")
    long_text = "я" * 64000
    valid = result_read_output(
        text=long_text,
        accepted_result_ref=result_ref(sha256=TEXT_SHA.replace("2", "3")),
    )
    with pytest.raises(ConfigError, match="sha256"):
        validate_work_result_read_output(valid, "output")


def test_work_result_read_output_v1_goal_and_assistant_return():
    with pytest.raises(ConfigError, match="goal"):
        validate_work_result_read_output(result_read_output(goal=""), "output")
    payload = result_read_output(assistant_return=assistant_return())
    assert validate_work_result_read_output(payload, "output") == payload


def test_event_id_composition_and_boundaries():
    assert validate_event_id(EVENT_ID, "event_id") == EVENT_ID
    max_id = f"{'p' * 64}:{'w' * 64}:{'r' * 64}"
    assert validate_event_id(max_id, "event_id") == max_id
    with pytest.raises(ConfigError, match="event_id"):
        validate_event_id(f"{'p' * 64}:{'w' * 64}:{'r' * 65}", "event_id")
    with pytest.raises(ConfigError, match="event_id"):
        validate_event_id("work_ar:work_1", "event_id")
    with pytest.raises(ConfigError, match="event_id"):
        validate_event_id("work_ar:work_1:result_1:extra", "event_id")
    with pytest.raises(ConfigError, match="work_provider"):
        validate_event_id(f"{'p' * 65}:work_1:result_1", "event_id")
    with pytest.raises(ConfigError, match="work_id"):
        validate_event_id("work_ar:Work_1:result_1", "event_id")


def test_event_payload_closed_and_event_id_matches_ref():
    payload = event_payload()
    assert validate_event_payload(payload, "payload") == payload
    assert event_sha256(payload) == (
        "c75e30354df61b5e062ae273bc8f47a7c516f7551aeaaf2e8aecd604aa060654"
    )
    with pytest.raises(ConfigError, match="event_id должен быть <work_provider>"):
        validate_event_payload(event_payload(event_id="work_ar:w2:r9"), "payload")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_event_payload({**payload, "extra": 1}, "payload")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_event_payload({"event_id": EVENT_ID}, "payload")


def test_event_receipt_shape_and_sha256():
    payload = event_receipt()
    assert (
        validate_event_payload(
            {
                "event_id": payload["event_id"],
                "conversation_ref": payload["conversation_ref"],
                "accepted_result_ref": payload["accepted_result_ref"],
                "reply_to": dict(REPLY_TO),
            },
            "payload",
        )
        == event_payload()
    )
    assert validate_event_receipt(payload, "receipt") == payload
    with pytest.raises(ConfigError, match="accepted_seq"):
        validate_event_receipt(event_receipt(accepted_seq=True), "receipt")
    with pytest.raises(ConfigError, match="accepted_seq"):
        validate_event_receipt(event_receipt(accepted_seq=0), "receipt")
    with pytest.raises(ConfigError, match="event_sha256"):
        validate_event_receipt(event_receipt(event_sha256="Z" * 64), "receipt")
    with pytest.raises(ConfigError, match="event_id должен быть <work_provider>"):
        validate_event_receipt(event_receipt(event_id="other:work_1:result_1"), "r")


def test_conversation_origin_closed_shape():
    payload = conversation_origin()
    assert validate_conversation_origin(payload, "origin") == payload
    with pytest.raises(ConfigError, match="kind"):
        validate_conversation_origin(conversation_origin(kind="turn"), "origin")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_conversation_origin({**payload, "extra": 1}, "origin")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_conversation_origin({"kind": "conversation"}, "origin")


def test_origin_read_envelopes():
    assert validate_origin_read_input(
        {"conversation_id": "a", "turn_id": "turn-01"}, "input"
    ) == {"conversation_id": "a", "turn_id": "turn-01"}
    payload = origin_read_output()
    assert validate_origin_read_output(payload, "output") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_origin_read_output({**payload, "extra": 1}, "output")
    with pytest.raises(ConfigError, match="cancel_requested"):
        validate_origin_read_output(origin_read_output(cancel_requested=1), "output")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_origin_read_input({"conversation_id": "a"}, "input")


def test_model_payload_builder_and_validator():
    payload = build_model_payload(TEXT, GOAL, result_ref())
    assert payload == {
        "kind": "work_result",
        "accepted_result_ref": result_ref(),
        "goal": GOAL,
        "excerpt_policy": "head4000_tail2000.v0",
        "text_sha256": TEXT_SHA,
        "total_chars": len(TEXT),
        "head": TEXT,
        "tail": "",
        "omitted_chars": 0,
    }
    assert validate_model_payload(payload, "model_payload") == payload


def test_model_payload_excerpt_slicing_counts_code_points():
    unit = "я🦉"
    text = unit * 3000
    payload = build_model_payload(text, GOAL, result_ref(sha256=TEXT_SHA))
    assert payload["total_chars"] == 6000
    assert payload["head"] == text
    assert payload["tail"] == ""
    assert payload["omitted_chars"] == 0
    extended = text + "x"
    payload = build_model_payload(extended, GOAL, result_ref(sha256=TEXT_SHA))
    assert payload["total_chars"] == 6001
    assert len(payload["head"]) == 4000
    assert len(payload["tail"]) == 2000
    assert payload["omitted_chars"] == 1


def test_model_payload_rejects_wrong_excerpt_policy_and_totals():
    payload = model_payload(excerpt_policy="head2000_tail2000.v0")
    with pytest.raises(ConfigError, match="excerpt_policy"):
        validate_model_payload(payload, "model_payload")
    with pytest.raises(ConfigError, match="total_chars"):
        validate_model_payload(model_payload(total_chars=0), "model_payload")
    with pytest.raises(ConfigError, match="соответствовать"):
        validate_model_payload(model_payload(total_chars=1), "model_payload")
    with pytest.raises(ConfigError, match="соответствовать"):
        validate_model_payload(model_payload(omitted_chars=5), "model_payload")
    with pytest.raises(ConfigError, match="kind"):
        validate_model_payload(model_payload(kind="user_result"), "model_payload")


def test_model_payload_excerpt_policy_shape_without_text():
    long_text = "я" * 6001
    sliced = build_model_payload(long_text, GOAL, result_ref())
    with pytest.raises(ConfigError, match="соответствовать"):
        validate_model_payload(
            {
                **sliced,
                "head": long_text,
                "tail": "",
                "omitted_chars": 0,
            },
            "model_payload",
        )
    assert validate_model_payload(sliced, "model_payload") == sliced
    boundary = build_model_payload("я" * 6000, GOAL, result_ref())
    assert validate_model_payload(boundary, "model_payload") == boundary
    with pytest.raises(ConfigError, match="соответствовать"):
        validate_model_payload(
            {
                **boundary,
                "head": boundary["head"][:3999] + "x",
            },
            "model_payload",
        )


def test_model_payload_closed_and_bool_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_model_payload({**model_payload(), "extra": 1}, "model_payload")
    with pytest.raises(ConfigError, match="total_chars"):
        validate_model_payload(model_payload(total_chars=True), "model_payload")
    with pytest.raises(ConfigError, match="omitted_chars"):
        validate_model_payload(model_payload(omitted_chars=False), "model_payload")
    with pytest.raises(ConfigError, match="total_chars"):
        validate_model_payload(model_payload(total_chars=64001), "model_payload")


def test_build_model_payload_input_limits():
    with pytest.raises(ConfigError, match="text"):
        build_model_payload("", GOAL, result_ref())
    with pytest.raises(ConfigError, match="text"):
        build_model_payload("я" * 64001, GOAL, result_ref())
    with pytest.raises(ConfigError, match="goal"):
        build_model_payload(TEXT, "я" * 8001, result_ref())
    with pytest.raises(ConfigError, match="sha256"):
        build_model_payload(TEXT, GOAL, result_ref(sha256="z" * 64))


def test_entry_trigger_user_and_work_forms():
    assert validate_entry_trigger(user_trigger(), "trigger") == user_trigger()
    assert validate_entry_trigger(work_trigger(), "trigger") == work_trigger()
    with pytest.raises(ConfigError, match="source_kind"):
        validate_entry_trigger({**user_trigger(), "source_kind": "timer"}, "trigger")
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_entry_trigger({**user_trigger(), "event_id": EVENT_ID}, "trigger")
    with pytest.raises(ConfigError, match="event_id должен быть <work_provider>"):
        validate_entry_trigger(work_trigger(event_id="x:y:z"), "trigger")


def test_entry_view_is_turn_view_without_input_id():
    view = entry_view()
    assert validate_entry_view(view, "entry") == view
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_entry_view({**view, "input_id": "i1"}, "entry")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_entry_view(
            {key: value for key, value in view.items() if key != "trigger"}, "entry"
        )
    assert validate_entry_view(entry_view(trigger=user_trigger()), "entry") == (
        entry_view(trigger=user_trigger())
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"accepted_seq": 0},
        {"accepted_seq": True},
        {"execution_seq": True},
        {"conversation_id": "Main"},
        {"state": "paused"},
        {"cancel_requested": 1},
    ],
)
def test_entry_view_bad_fields_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_entry_view(entry_view(**overrides), "entry")


def test_history_v2_input_limits():
    payload = {"conversation_id": "a", "before_entry_seq": None, "limit": 10}
    assert validate_history_v2_input(payload, "input") == payload
    assert validate_history_v2_input(
        {"conversation_id": "a", "before_entry_seq": 1, "limit": 100}, "input"
    ) == {"conversation_id": "a", "before_entry_seq": 1, "limit": 100}
    with pytest.raises(ConfigError, match="limit"):
        validate_history_v2_input(
            {"conversation_id": "a", "before_entry_seq": None, "limit": 101}, "input"
        )
    with pytest.raises(ConfigError, match="limit"):
        validate_history_v2_input(
            {"conversation_id": "a", "before_entry_seq": None, "limit": 0}, "input"
        )
    with pytest.raises(ConfigError, match="before_entry_seq"):
        validate_history_v2_input(
            {"conversation_id": "a", "before_entry_seq": True, "limit": 10}, "input"
        )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_history_v2_input({**payload, "extra": 1}, "input")


def test_history_v2_output_entries():
    payload = history_v2_output()
    assert validate_history_v2_output(payload, "output") == payload
    empty = {"conversation_id": "a", "entries": [], "next_before_entry_seq": None}
    assert validate_history_v2_output(empty, "output") == empty
    with pytest.raises(ConfigError, match="entries должен быть массивом"):
        validate_history_v2_output(
            {"conversation_id": "a", "entries": {}, "next_before_entry_seq": None},
            "output",
        )
    with pytest.raises(ConfigError, match="entries\\[0\\]"):
        validate_history_v2_output(
            history_v2_output(entries=[entry_view(accepted_seq=0)]), "output"
        )
    with pytest.raises(ConfigError, match="next_before_entry_seq"):
        validate_history_v2_output(history_v2_output(next_before_entry_seq=0), "output")


def test_result_get_input_closed():
    payload = {"conversation_id": "a", "event_id": EVENT_ID}
    assert validate_result_get_input(payload, "input") == payload
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_result_get_input({**payload, "extra": 1}, "input")
    with pytest.raises(ConfigError, match="event_id"):
        validate_result_get_input({"conversation_id": "a", "event_id": "no:shape"}, "i")


def test_result_get_output_composite_accepted():
    payload = result_get_output()
    assert validate_result_get_output(payload, "output") == payload


@pytest.mark.parametrize(
    "overrides",
    [
        {"receipt": event_receipt(accepted_seq=2)},
        {"entry": entry_view(conversation_id="b")},
        {"source": {"goal": "другая цель", "text": TEXT}},
        {"model_payload": model_payload(total_chars=999)},
    ],
)
def test_result_get_output_cross_field_mismatches_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_result_get_output(overrides, "output")


def test_result_get_output_hash_and_ref_mismatches_rejected():
    with pytest.raises(ConfigError, match="text_sha256"):
        validate_result_get_output(
            result_get_output(
                entry=entry_view(trigger=work_trigger(text_sha256=HEX64))
            ),
            "output",
        )
    foreign_ref = result_ref(sha256=HEX64)
    with pytest.raises(ConfigError, match="sha256"):
        validate_result_get_output(
            result_get_output(
                receipt=event_receipt(accepted_result_ref=foreign_ref),
                entry=entry_view(trigger=work_trigger(accepted_result_ref=foreign_ref)),
                model_payload=model_payload(accepted_result_ref=foreign_ref),
            ),
            "output",
        )
    with pytest.raises(ConfigError, match="event_id"):
        validate_result_get_output(
            result_get_output(
                receipt=event_receipt(event_id="work_ar:work_1:result_2")
            ),
            "output",
        )
    with pytest.raises(ConfigError, match="accepted_result_ref"):
        validate_result_get_output(
            result_get_output(
                model_payload=model_payload(
                    accepted_result_ref=result_ref(result_id="result_2")
                )
            ),
            "output",
        )
    with pytest.raises(ConfigError, match="source_kind"):
        validate_result_get_output(
            result_get_output(entry=entry_view(trigger=user_trigger())), "output"
        )


def test_result_get_output_excerpt_mismatch_rejected():
    text = "я🦉" * 3000 + "x"
    text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    ref = result_ref(sha256=text_sha)
    model = build_model_payload(text, GOAL, ref)
    model["head"] = model["head"][:-1] + "x"
    payload = {
        "receipt": event_receipt(accepted_result_ref=ref),
        "entry": entry_view(
            trigger=work_trigger(accepted_result_ref=ref, text_sha256=text_sha)
        ),
        "source": {"goal": GOAL, "text": text},
        "model_payload": model,
    }
    with pytest.raises(ConfigError, match="выдержкой"):
        validate_result_get_output(payload, "output")


def test_publication_and_receipt_shapes():
    assert validate_publication(publication(), "output") == publication()
    assert validate_publication_receipt(publication_receipt(), "output") == (
        publication_receipt()
    )
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_publication({**publication(), "extra": 1}, "output")
    with pytest.raises(ConfigError, match="publication_id"):
        validate_publication(publication(publication_id="P1"), "output")
    with pytest.raises(ConfigError, match="publication_sha256"):
        validate_publication_receipt(
            publication_receipt(publication_sha256="short"), "output"
        )


def test_execute_v1_input_invocation_context_envelope():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "задача"},
    ]
    payload = {"messages": messages, "invocation_context": {"launch_id": HEX64}}
    assert validate_execute_v1_input(payload, "input") == payload
    nullable = {"messages": messages, "invocation_context": None}
    assert validate_execute_v1_input(nullable, "input") == nullable
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_execute_v1_input(
            {"messages": messages, "invocation_context": None, "extra": 1}, "input"
        )
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_execute_v1_input({"messages": messages}, "input")
    with pytest.raises(ConfigError, match="invocation_context"):
        validate_execute_v1_input({"messages": messages, "invocation_context": 5}, "i")


def test_invocation_context_byte_boundary():
    value = {"v": "🦉" * 2046}
    assert len(canonical_json(value).encode("utf-8")) == 8192
    assert validate_execute_v1_input(
        {"messages": agent_messages(), "invocation_context": value}, "input"
    )
    bigger = {"v": "🦉" * 2046 + "x"}
    assert len(canonical_json(bigger).encode("utf-8")) == 8193
    with pytest.raises(ConfigError, match="8192"):
        validate_execute_v1_input(
            {"messages": agent_messages(), "invocation_context": bigger}, "input"
        )


def test_tools_v1_input_envelopes():
    payload = {"invocation_context": None}
    assert validate_list_v1_input(payload, "input") == payload
    call = {
        "name": "gitlab_pipelines",
        "arguments": {"project": "n"},
        "tool_call_id": "c1",
        "invocation_context": {"v": "🦉" * 2046},
    }
    assert validate_call_v1_input(call, "input") == call
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_list_v1_input({"invocation_context": None, "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_call_v1_input({"name": "a", "arguments": {}}, "input")
    with pytest.raises(ConfigError, match="name"):
        validate_call_v1_input({**call, "name": "Bad-Name"}, "input")
    with pytest.raises(ConfigError, match="invocation_context"):
        validate_call_v1_input(
            {**call, "invocation_context": {"v": "🦉" * 2046 + "x"}}, "input"
        )


@pytest.mark.asyncio
async def test_work_client_accept_sends_exact_payload_and_correlates_key():
    calls = []
    outcome = admission()
    payload = accept_input()
    result = await WorkClient(caller(outcome, calls)).accept(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == outcome
    shifted = admission(key=admission_key(issuer_instance_id="other"))
    with pytest.raises(ServiceError) as exc_info:
        await WorkClient(caller(shifted, [])).accept(payload, None)
    assert exc_info.value.code == "work_protocol_error"


@pytest.mark.asyncio
async def test_work_client_lookup_correlates_admission_key():
    payload = {"key": KEY}
    assert await WorkClient(caller(lookup_output_found(), [])).lookup(payload) == (
        lookup_output_found()
    )
    assert await WorkClient(caller({"status": "not_found"}, [])).lookup(payload) == {
        "status": "not_found"
    }
    mismatched = lookup_output_found(
        admission=admission(key=admission_key(launch_id="b" * 64))
    )
    with pytest.raises(ServiceError) as exc_info:
        await WorkClient(caller(mismatched, [])).lookup(payload, None)
    assert exc_info.value.code == "work_protocol_error"


@pytest.mark.asyncio
async def test_work_client_result_read_correlates_ref():
    payload = {"accepted_result_ref": result_ref()}
    v0_outcome = {"accepted_result_ref": result_ref(), "text": TEXT}
    assert await WorkClient(caller(result_read_output(), [])).result_read(payload) == (
        result_read_output()
    )
    assert (
        await WorkClient(caller(v0_outcome, [])).result_read_v0(payload) == v0_outcome
    )
    other = {"accepted_result_ref": result_ref(result_id="result_2")}
    with pytest.raises(ServiceError):
        await WorkClient(
            caller(
                {
                    "accepted_result_ref": other["accepted_result_ref"],
                    "text": TEXT,
                    "goal": GOAL,
                    "assistant_return": None,
                },
                [],
            )
        ).result_read(payload)
    with pytest.raises(ServiceError):
        await WorkClient(caller(other, [])).result_read_v0(payload)


@pytest.mark.asyncio
async def test_work_client_bad_input_skips_caller():
    calls = []
    client = WorkClient(caller(admission(), calls))
    for payload in (
        {},
        accept_input(key=admission_key(launch_id="short")),
        accept_input(snapshot=launch_snapshot(goal="   ")),
        {"key": KEY},
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.accept(payload, None)
        assert exc_info.value.code == "bad_request"
    assert calls == []


@pytest.mark.asyncio
async def test_work_client_rejects_bad_output():
    for outcome in (admission(launch_id="bad"), {"key": KEY, "work_ref": work_ref()}):
        with pytest.raises(ServiceError) as exc_info:
            await WorkClient(caller(outcome, [])).accept(accept_input(), None)
        assert exc_info.value.code == "work_protocol_error"


@pytest.mark.asyncio
async def test_ar_client_result_accept_validates_and_correlates():
    payload = event_payload()
    receipt = event_receipt()
    calls = []
    assert (
        await ARAssistantClient(caller(receipt, calls)).result_accept(payload, CTX)
        == receipt
    )
    assert calls == [(payload, CTX)]
    for outcome in (
        event_receipt(event_id="work_ar:work_1:result_2"),
        event_receipt(conversation_ref=conversation_ref(conversation_id="b")),
        event_receipt(accepted_result_ref=result_ref(result_id="result_2")),
        event_receipt(event_sha256="0" * 64),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await ARAssistantClient(caller(outcome, [])).result_accept(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"


@pytest.mark.asyncio
async def test_ar_client_result_accept_bad_input_skips_caller():
    calls = []
    client = ARAssistantClient(caller(event_receipt(), calls))
    for payload in (
        {},
        event_payload(event_id="broken"),
        event_payload(reply_to={}),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.result_accept(payload, None)
        assert exc_info.value.code == "bad_request"
    assert calls == []


@pytest.mark.asyncio
async def test_ar_client_result_get_composite():
    payload = {"conversation_id": "a", "event_id": EVENT_ID}
    calls = []
    outcome = result_get_output()
    assert (
        await ARAssistantClient(caller(outcome, calls)).result_get(payload, CTX)
        == outcome
    )
    assert calls == [(payload, CTX)]
    for bad in (
        result_get_output(entry=entry_view(conversation_id="b")),
        result_get_output(receipt=event_receipt(event_id="work_ar:w:r")),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await ARAssistantClient(caller(bad, [])).result_get(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"


@pytest.mark.asyncio
async def test_ar_client_get_v2_history_v2_origin_read():
    turn_payload = {"conversation_id": "a", "turn_id": "t1"}
    assert await ARAssistantClient(caller(entry_view(), [])).get_v2(turn_payload) == (
        entry_view()
    )
    history_payload = {"conversation_id": "a", "before_entry_seq": None, "limit": 10}
    assert (
        await ARAssistantClient(caller(history_v2_output(), [])).history_v2(
            history_payload
        )
        == history_v2_output()
    )
    origin_payload = {"conversation_id": "a", "turn_id": "turn-01"}
    assert (
        await ARAssistantClient(caller(origin_read_output(), [])).origin_read(
            origin_payload
        )
        == origin_read_output()
    )
    for method, payload, outcome in (
        ("get_v2", turn_payload, entry_view(conversation_id="b")),
        ("history_v2", history_payload, history_v2_output(conversation_id="b")),
        (
            "origin_read",
            origin_payload,
            origin_read_output(
                origin=conversation_origin(
                    conversation_ref=conversation_ref(conversation_id="b")
                )
            ),
        ),
        ("origin_read", origin_payload, origin_read_output(origin=None)),
    ):
        with pytest.raises(ServiceError) as exc_info:
            await getattr(ARAssistantClient(caller(outcome, [])), method)(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"


@pytest.mark.asyncio
async def test_ar_client_get_v2_uses_entry_view_shape():
    view = entry_view()
    payload = {"conversation_id": "a", "turn_id": "t1"}
    assert await ARAssistantClient(caller(view, [])).get_v2(payload) == view
    for bad in (
        {"turn_id": "t1"},
        sc_turn_view(),
        {**entry_view(), "trigger": None},
        {**entry_view(), "trigger": user_trigger(), "input_id": "i1"},
    ):
        with pytest.raises(ServiceError) as exc_info:
            await ARAssistantClient(caller(bad, [])).get_v2(payload, None)
        assert exc_info.value.code == "assistant_protocol_error"


class Recorder:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.mutates = False

    async def __call__(self, payload, context):
        self.calls.append((payload, context))
        if self.mutates and len(self.calls) == 1:
            payload["invocation_context"]["v"] = "ИЗМЕНЕНО"
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def agent_messages():
    return [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "задача"},
    ]


def agent_v1_output():
    return {
        "text": "итог",
        "appended_messages": [
            {"role": "assistant", "content": "итог", "tool_calls": []}
        ],
        "model_calls": 1,
        "tool_calls": 0,
    }


def list_output():
    return {
        "tools": [
            {
                "name": "gitlab_pipelines",
                "description": "Прочитать состояние пайплайна",
                "input_schema": {"type": "object"},
            }
        ]
    }


@pytest.mark.asyncio
async def test_agent_v1_client_sends_exact_payload():
    recorder = Recorder(agent_v1_output())
    messages = agent_messages()
    invocation_context = {"launch_id": HEX64}
    result = await AgentV1Client(recorder).execute_v1(messages, invocation_context, CTX)
    assert recorder.calls == [
        (
            {"messages": messages, "invocation_context": invocation_context},
            CTX,
        )
    ]
    assert result == agent_v1_output()


@pytest.mark.asyncio
async def test_agent_v1_client_freezes_envelope_once():
    recorder = Recorder(agent_v1_output(), agent_v1_output())
    recorder.mutates = True
    client = AgentV1Client(recorder)
    messages = agent_messages()
    invocation_context = {"v": "🦉" * 2046}
    await client.execute_v1(messages, invocation_context, None)
    assert invocation_context == {"v": "🦉" * 2046}
    assert recorder.calls[0][0]["invocation_context"] == {"v": "ИЗМЕНЕНО"}
    await client.execute_v1(messages, invocation_context, None)
    assert recorder.calls[1][0]["invocation_context"] == {"v": "🦉" * 2046}
    assert recorder.calls[0][0] is not recorder.calls[1][0]


@pytest.mark.asyncio
async def test_agent_v1_client_bad_invocation_context_skips_caller():
    recorder = Recorder()
    client = AgentV1Client(recorder)
    for invocation_context in (
        {"v": "🦉" * 2046 + "x"},
        {"v": object()},
        5,
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.execute_v1(agent_messages(), invocation_context, None)
        assert exc_info.value.code == "bad_request"
    assert recorder.calls == []


@pytest.mark.asyncio
async def test_agent_v1_client_rejects_bad_output():
    with pytest.raises(ServiceError) as exc_info:
        await AgentV1Client(Recorder({"text": ""})).execute_v1(
            agent_messages(), None, None
        )
    assert exc_info.value.code == "agent_protocol_error"


@pytest.mark.asyncio
async def test_tools_v1_client_sends_payloads_with_independent_copies():
    list_recorder = Recorder(list_output())
    call_recorder = Recorder({"status": "ok", "content": "готово"})
    client = ToolsV1Client(list_recorder, call_recorder)
    invocation_context = {"v": "🦉" * 2046}
    assert await client.list_v1(invocation_context, CTX) == list_output()
    arguments = {"project": "nimbus/nimbus-web"}
    assert await client.call_v1(
        "gitlab_pipelines", arguments, "c1", invocation_context, CTX
    ) == {
        "status": "ok",
        "content": "готово",
    }
    assert list_recorder.calls == [({"invocation_context": invocation_context}, CTX)]
    assert call_recorder.calls == [
        (
            {
                "name": "gitlab_pipelines",
                "arguments": arguments,
                "tool_call_id": "c1",
                "invocation_context": invocation_context,
            },
            CTX,
        )
    ]
    assert (
        list_recorder.calls[0][0]["invocation_context"]
        is not call_recorder.calls[0][0]["invocation_context"]
    )
    assert list_recorder.calls[0][0]["invocation_context"] is not invocation_context
    assert call_recorder.calls[0][0]["invocation_context"] is not invocation_context


@pytest.mark.asyncio
async def test_tools_v1_client_bad_input_skips_caller():
    call_recorder = Recorder()
    client = ToolsV1Client(Recorder(), call_recorder)
    with pytest.raises(ServiceError) as exc_info:
        await client.list_v1({"v": "🦉" * 2046 + "x"}, None)
    assert exc_info.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc_info:
        await client.call_v1("Bad-Name", {}, "c1", None, None)
    assert exc_info.value.code == "bad_request"
    assert call_recorder.calls == []


@pytest.mark.asyncio
async def test_tools_v1_client_rejects_bad_output():
    client = ToolsV1Client(Recorder({"tools": 5}), Recorder({"status": "ok"}))
    with pytest.raises(ServiceError) as exc_info:
        await client.list_v1(None, None)
    assert exc_info.value.code == "tools_protocol_error"
    with pytest.raises(ServiceError) as exc_info:
        await client.call_v1("a", {}, "c1", None, None)
    assert exc_info.value.code == "tools_protocol_error"
