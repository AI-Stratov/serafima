"""Raw hashes, routing authority and typed return correlation boundaries."""

from __future__ import annotations

import copy
import hashlib
import importlib.resources
import json

import pytest

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.clients.assistant_change import AssistantChangeClient
from serafima_plugin_sdk.clients.change_ingress import (
    ChangeIngressClient,
    ChangeRouteClient,
)
from serafima_plugin_sdk.contracts import change as c
from serafima_plugin_sdk.contracts import change_execution as e
from serafima_plugin_sdk.contracts import change_ingress as i
from serafima_plugin_sdk.contracts import change_outcome as o
from serafima_plugin_sdk.contracts.assistant_outcomes import validate_entry_view_v3

CORPUS = json.loads(
    importlib.resources.files("serafima_plugin_sdk")
    .joinpath("resources/change_ingress/vectors.json")
    .read_text()
)
POSITIVE = CORPUS["positive"]
VALIDATORS = {
    "authority": i.validate_change_authority,
    "source_ref": i.validate_change_source_ref,
    "source_policy": i.validate_change_source_policy,
    "sources_input": i.validate_change_sources_input,
    "sources_output": i.validate_change_sources_output,
    "route_ref": i.validate_change_route_ref,
    "route": i.validate_change_route,
    "route_read_input": i.validate_change_route_read_input,
    "route_read_output": i.validate_change_route_read_output,
    "ingress": i.validate_change_ingress,
    "ingress_receipt": i.validate_change_ingress_receipt,
    "ingress_cancel_input": i.validate_change_ingress_cancel_input,
    "ingress_cancel_receipt": i.validate_change_ingress_cancel_receipt,
    "ingress_lookup_output": i.validate_change_ingress_lookup_output,
    "ingress_read_output": i.validate_change_ingress_read_output,
    "outcomes_input": o.validate_change_outcomes_input,
    "outcomes_output": o.validate_change_outcomes_output,
    "outcome_ref": o.validate_change_outcome_ref,
    "outcome": o.validate_change_outcome,
    "outcome_read_input": o.validate_change_outcome_read_input,
    "outcome_read_output": o.validate_change_outcome_read_output,
    "assistant_event": o.validate_assistant_change_event,
    "assistant_receipt": o.validate_assistant_change_receipt,
    "assistant_trigger": o.validate_assistant_change_trigger,
    "entry_v4": o.validate_entry_view_v4,
    "history_v4_input": o.validate_history_v4_input,
    "history_v4_output": o.validate_history_v4_output,
    "assistant_get_input": o.validate_assistant_change_get_input,
    "assistant_get_output": o.validate_assistant_change_get_output,
}


@pytest.mark.parametrize("kind", POSITIVE)
def test_positive_vectors(kind):
    value = copy.deepcopy(POSITIVE[kind])
    assert VALIDATORS[kind](value) == value


@pytest.mark.parametrize("vector", CORPUS["negative"], ids=lambda row: row["name"])
def test_negative_vectors(vector):
    with pytest.raises(ConfigError):
        VALIDATORS[vector["validator"]](copy.deepcopy(vector["value"]))


@pytest.mark.parametrize("value", [None, [], True, 1, "untrusted"])
def test_closed_objects_reject_nonobjects(value):
    for validator in VALIDATORS.values():
        with pytest.raises(ConfigError):
            validator(value)


def test_raw_hash_is_checked_before_parse(monkeypatch):
    calls = []

    def parser(raw):
        calls.append(raw)
        raise AssertionError("untrusted bytes reached parser")

    monkeypatch.setattr(e, "parse_change_json", parser)
    with pytest.raises(ConfigError, match="hash mismatch"):
        i.parse_change_owned_json(
            "not JSON", "0" * 64, i.validate_change_route, "route"
        )
    assert calls == []


@pytest.mark.parametrize(
    "raw", ['{"a":1,"a":2}', '{"a":NaN}', '{"a":1.0}', '"\\ud800"', "[" * 2000]
)
def test_hash_correct_invalid_json_remains_invalid(raw):
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with pytest.raises(ConfigError):
        i.parse_change_owned_json(raw, digest, i.validate_change_route, "route")


def test_hash_correct_duplicate_route_key_cannot_hide_foreign_origin():
    raw = '{"origin":null,' + POSITIVE["route_read_output"]["route_json"][1:]
    value = copy.deepcopy(POSITIVE["route_read_output"])
    value["route_json"] = raw
    value["route_ref"]["sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    with pytest.raises(ConfigError):
        i.validate_change_route_read_output(value)


def test_exact_utf8_bytes_are_preserved_without_recanonicalizing():
    route = copy.deepcopy(POSITIVE["route"])
    route["project_snapshot"] = {
        "project": {
            "project_id": "unicode",
            "title": "Проверка 🧪\n<safe>",
            "archived": False,
        },
        "resource_revision": "ws2",
    }
    raw = "\n" + json.dumps(route, ensure_ascii=False, indent=2) + "\n"
    value = {
        "route_ref": {
            **POSITIVE["route_ref"],
            "sha256": hashlib.sha256(raw.encode()).hexdigest(),
        },
        "route_json": raw,
    }
    assert i.validate_change_route_read_output(value) == value
    assert e.change_sha256(route) != value["route_ref"]["sha256"]


@pytest.mark.parametrize(
    "path",
    [
        ("origin",),
        ("result_target",),
        ("context_snapshot", "project_ref"),
        ("context_snapshot", "project_resource_revision"),
    ],
)
def test_routed_ingress_preserves_all_four_frozen_null_guards(path):
    value = copy.deepcopy(POSITIVE["ingress"])
    target = value["execution_input"]["snapshot"]
    for name in path[:-1]:
        target = target[name]
    target[path[-1]] = "model-controlled"
    with pytest.raises(ConfigError):
        i.validate_change_ingress(value)
    with pytest.raises(ConfigError):
        c.validate_accept_input(value["execution_input"])


def test_ui_trigger_is_explicit_and_does_not_fabricate_a_user_origin():
    value = copy.deepcopy(POSITIVE["route"])
    value["origin"] = {
        "kind": "workspace_command",
        "request_id": "explicit-start",
        "expected_resource_revision": "ws2",
        "proposal_ref": {
            "provider_instance_id": "workspace",
            "proposal_id": "proposal1",
            "sha256": "f" * 64,
        },
    }
    assert i.validate_change_route(value) == value
    value["origin"]["approved"] = True
    with pytest.raises(ConfigError):
        i.validate_change_route(value)


def test_tombstone_and_existing_admission_are_distinct_closed_results():
    closed = copy.deepcopy(POSITIVE["ingress_cancel_receipt"])
    assert i.validate_change_ingress_lookup_output(
        {"status": "closed", "receipt": closed}
    )
    admitted = {
        **closed,
        "status": "admitted",
        "admission": POSITIVE["ingress_receipt"]["admission"],
    }
    assert i.validate_change_ingress_cancel_receipt(admitted) == admitted
    with pytest.raises(ConfigError):
        i.validate_change_ingress_lookup_output(
            {"status": "closed", "receipt": admitted}
        )
    assert i.validate_change_ingress_lookup_output({"status": "not_found"}) == {
        "status": "not_found"
    }


@pytest.mark.parametrize("kind", ["failed", "cancelled", "blocked_unknown"])
def test_nonaccepted_outcome_has_exact_bounded_immutable_facts(kind):
    value = copy.deepcopy(POSITIVE["outcome"])
    value["kind"] = kind
    view = value["payload"]["summary"]
    view["phase"] = "blocked" if kind == "blocked_unknown" else kind
    view["reason"] = "outcome_unknown" if kind == "blocked_unknown" else kind
    assert o.validate_change_outcome(value) == value
    view["revision"] = "w2"
    with pytest.raises(ConfigError):
        o.validate_change_outcome(value)


def test_new_history_does_not_turn_change_return_into_report_or_user_input():
    value = copy.deepcopy(POSITIVE["entry_v4"])
    assert o.validate_entry_view_v4(value) == value
    with pytest.raises(ConfigError):
        validate_entry_view_v3(value, "entry")
    value["trigger"]["source_kind"] = "user_input"
    with pytest.raises(ConfigError):
        o.validate_entry_view_v4(value)


def test_event_id_uses_distinct_namespace_and_full_immutable_refs():
    event = POSITIVE["assistant_event"]
    assert (
        o.change_event_id(
            event["outcome_ref"],
            event["route_ref"],
            POSITIVE["authority"]["scope_sha256"],
        )
        == event["event_id"]
    )
    changed = {**event["outcome_ref"], "sha256": "c" * 64}
    assert (
        o.change_event_id(
            changed, event["route_ref"], POSITIVE["authority"]["scope_sha256"]
        )
        != event["event_id"]
    )


@pytest.mark.parametrize("kind", ["route_read_output", "outcome_read_output"])
def test_raw_byte_bounds_precede_parse(kind):
    value = copy.deepcopy(POSITIVE[kind])
    prefix = "route" if kind == "route_read_output" else "outcome"
    value[prefix + "_json"] += " " * (
        i.INGRESS_MAX_BYTES if prefix == "route" else o.OUTCOME_MAX_BYTES
    )
    value[prefix + "_ref"]["sha256"] = hashlib.sha256(
        value[prefix + "_json"].encode()
    ).hexdigest()
    with pytest.raises(ConfigError, match="byte limit"):
        VALIDATORS[kind](value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "client,method,input_kind,output_kind,mutation",
    [
        (
            ChangeIngressClient,
            "ingress",
            "ingress",
            "ingress_receipt",
            "ingress_sha256",
        ),
        (
            ChangeIngressClient,
            "cancel",
            "ingress_cancel_input",
            "ingress_cancel_receipt",
            "request_id",
        ),
        (ChangeRouteClient, "read", "route_read_input", "route_read_output", None),
        (
            AssistantChangeClient,
            "accept",
            "assistant_event",
            "assistant_receipt",
            "event_sha256",
        ),
    ],
)
async def test_clients_correlate_validly_shaped_foreign_replies(
    client, method, input_kind, output_kind, mutation
):
    payload = copy.deepcopy(POSITIVE[input_kind])
    result = copy.deepcopy(POSITIVE[output_kind])
    if mutation is not None:
        result[mutation] = "f" * 64
    else:
        route = copy.deepcopy(POSITIVE["route"])
        route["route_id"] = "f" * 64
        result["route_json"] = json.dumps(
            route, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        result["route_ref"]["route_id"] = route["route_id"]
        result["route_ref"]["sha256"] = hashlib.sha256(
            result["route_json"].encode()
        ).hexdigest()

    async def caller(value, context):
        return result

    with pytest.raises(ServiceError) as caught:
        await getattr(client(caller), method)(payload)
    assert caught.value.code.endswith("protocol_error")


@pytest.mark.asyncio
async def test_invalid_ingress_never_dispatches():
    calls = []

    async def caller(payload, context):
        calls.append(payload)
        return POSITIVE["ingress_receipt"]

    value = copy.deepcopy(POSITIVE["ingress"])
    value["route_ref"]["sha256"] = "not-a-hash"
    with pytest.raises(ServiceError) as caught:
        await ChangeIngressClient(caller).ingress(value)
    assert caught.value.code == "bad_request"
    assert calls == []


@pytest.mark.asyncio
async def test_get_v4_checks_exact_conversation_turn_and_history_continuation():
    value = copy.deepcopy(POSITIVE["entry_v4"])

    async def caller(payload, context):
        return copy.deepcopy(value)

    client = AssistantChangeClient(caller)
    query = {name: value[name] for name in ("conversation_id", "turn_id")}
    assert await client.get_v4(query) == value
    value["turn_id"] = "foreign-turn"
    with pytest.raises(ServiceError) as error:
        await client.get_v4(query)
    assert error.value.code == "assistant_change_protocol_error"
    value = copy.deepcopy(POSITIVE["history_v4_output"])
    value["next_before_entry_seq"] = value["entries"][0]["accepted_seq"] + 1
    with pytest.raises(ServiceError) as error:
        await client.history_v4(POSITIVE["history_v4_input"])
    assert error.value.code == "assistant_change_protocol_error"


def test_outcome_order_is_numeric_not_lexicographic_and_cursor_is_exact():
    value = copy.deepcopy(POSITIVE["outcomes_output"])
    first = value["items"][0]
    first["work_revision"] = "w2"
    second = copy.deepcopy(first)
    second["work_revision"] = "w10"
    second["outcome_ref"]["outcome_id"] = "c" * 64
    value["items"] = [first, second]
    value["next_after_revision"] = "w10"
    assert o.validate_change_outcomes_output(value) == value
    value["items"] = [second, first]
    with pytest.raises(ConfigError):
        o.validate_change_outcomes_output(value)


@pytest.mark.parametrize(
    "revision", [True, "w0", "w02", "w18446744073709551616", "w-1"]
)
def test_outcome_revision_uses_frozen_u64_work_namespace(revision):
    value = copy.deepcopy(POSITIVE["outcomes_input"])
    value["after_revision"] = revision
    with pytest.raises(ConfigError):
        o.validate_change_outcomes_input(value)


@pytest.mark.asyncio
async def test_source_cursor_cannot_skip_unreported_items():
    async def caller(payload, context):
        return {**POSITIVE["sources_output"], "next_cursor": "cs2"}

    with pytest.raises(ServiceError):
        await ChangeIngressClient(caller).sources({"cursor": None, "limit": 32})


@pytest.mark.parametrize("commit", ["f" * 40, "f" * 64])
def test_full_pinned_commit_preserves_both_frozen_git_sha_formats(commit):
    ref = {**POSITIVE["source_ref"], "commit_sha": commit}
    assert i.validate_change_source_ref(ref) == ref


def test_accepted_outcome_uses_exact_existing_result_protocol():
    old = json.loads(
        importlib.resources.files("serafima_plugin_sdk")
        .joinpath("resources/code_change/vectors.json")
        .read_text()
    )
    result = copy.deepcopy(
        next(
            row["value"]
            for row in old
            if row["contract"] == "result_read_output" and row["valid"]
        )
    )
    value = copy.deepcopy(POSITIVE["outcome"])
    value.update(
        kind="accepted",
        payload=result,
        work_ref=result["accepted_result_ref"]["work_ref"],
    )
    assert o.validate_change_outcome(value) == value
    value["payload"] = {
        "accepted_result_ref": result["accepted_result_ref"],
        "text": result["text"],
    }
    with pytest.raises(ConfigError):
        o.validate_change_outcome(value)


@pytest.mark.parametrize("missing", ["execution_input", "route_ref", "ingress_sha256"])
def test_first_cancel_requires_retained_input_and_full_fingerprint(missing):
    value = copy.deepcopy(POSITIVE["ingress_cancel_input"])
    value.pop(missing)
    with pytest.raises(ConfigError):
        i.validate_change_ingress_cancel_input(value)


def test_source_verifier_artifact_uses_existing_closed_package_identity():
    old = json.loads(
        importlib.resources.files("serafima_plugin_sdk")
        .joinpath("resources/code_change/vectors.json")
        .read_text()
    )
    review = next(
        row["value"] for row in old if row["contract"] == "review" and row["valid"]
    )
    artifact = copy.deepcopy(review["verifier_artifact"])
    assert i.validate_change_verifier_artifact(artifact) == artifact
    with pytest.raises(ConfigError):
        i.validate_change_verifier_artifact({**artifact, "authority": True})


@pytest.mark.asyncio
async def test_return_flush_correlates_existing_work_view_without_new_wire_shape():
    view = json.loads(
        importlib.resources.files("serafima_plugin_sdk")
        .joinpath("resources/change_ingress/vectors.json")
        .read_text()
    )["support"]["work_view"]

    async def caller(payload, context):
        return view

    assert (
        await ChangeIngressClient(caller).flush_return({"work_ref": view["work_ref"]})
        == view
    )
    with pytest.raises(ServiceError):
        await ChangeIngressClient(caller).flush_return(
            {"work_ref": {**view["work_ref"], "work_id": "foreign"}}
        )


def test_maximal_frozen_reference_counts_fit_summary_without_truncating_reason():
    work = {"provider_instance_id": "🧪" * 128, "work_id": "a" * 64}
    refs = [
        {"work_ref": work, "stage_id": ("stage" + str(n)).ljust(64, "a")}
        for n in range(68)
    ]
    value = {
        "work_ref": work,
        "revision": "w18446744073709551615",
        "phase": "blocked",
        "reason": "🧪" * 4000,
        "cancel_requested": True,
        "unfinished_stages": refs,
        "unfinished_claims": [
            {
                "claim_id": name,
                "kind": name,
                "state": "interrupted",
                "subject_sha256": "f" * 64,
                "packet_sha256": None,
            }
            for name in ("review", "closure")
        ],
        "unresolved_cleanup": [{"stage_ref": ref, "status": "unknown"} for ref in refs],
    }
    assert o.validate_change_terminal_summary(value) == value
    assert len(e.canonical_change_bytes(value)) < o.SUMMARY_MAX_BYTES
    assert value["reason"] == "🧪" * 4000
    value["unfinished_stages"].append({"work_ref": work, "stage_id": "one_more"})
    with pytest.raises(ConfigError):
        o.validate_change_terminal_summary(value)


@pytest.mark.parametrize(
    "fault",
    [
        "foreign_stage",
        "duplicate_stage",
        "finished_claim",
        "extra_claim",
        "fake_available",
        "bool_size",
    ],
)
def test_bounded_summary_and_unavailable_audit_do_not_invent_proof(fault):
    value = copy.deepcopy(POSITIVE["outcome"])
    summary = value["payload"]["summary"]
    ref = {"work_ref": value["work_ref"], "stage_id": "stage1"}
    if fault == "foreign_stage":
        summary["unfinished_stages"] = [
            {
                "work_ref": {**value["work_ref"], "work_id": "foreign"},
                "stage_id": "stage1",
            }
        ]
    elif fault == "duplicate_stage":
        summary["unfinished_stages"] = [ref, ref]
    elif fault in ("finished_claim", "extra_claim"):
        claim = {
            "claim_id": "review",
            "kind": "review",
            "state": "finished" if fault == "finished_claim" else "interrupted",
            "subject_sha256": "f" * 64,
            "packet_sha256": None,
        }
        summary["unfinished_claims"] = (
            [claim]
            if fault == "finished_claim"
            else [dict(claim, claim_id=f"claim{n}") for n in range(3)]
        )
    elif fault == "fake_available":
        value["payload"]["view_audit"]["status"] = "available"
    else:
        value["payload"]["view_audit"]["size_bytes"] = True
    with pytest.raises(ConfigError):
        o.validate_change_outcome(value)
