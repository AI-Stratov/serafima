"""Authority, raw-byte and capability correlation boundaries."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import importlib.metadata
import json
from pathlib import Path

import pytest
from packaging.requirements import Requirement

import serafima_plugin_api as api
import serafima_plugin_sdk as sdk

CORPUS = json.loads((Path(__file__).parent / "data/availability-v1.json").read_text())
POSITIVE = CORPUS["positive"]
VALIDATORS = {
    "scope": sdk.validate_directory_scope,
    "snapshot_body": sdk.validate_directory_snapshot_body,
    "snapshot_output": sdk.validate_directory_snapshot_output,
    "ack": sdk.validate_directory_publication_ack,
    "check_input": sdk.validate_assistant_directory_check_input,
    "check_output": sdk.validate_assistant_directory_check_output,
    "enrich": sdk.validate_context_enrich_output,
    "tools": sdk.validate_tools_list_v2_output,
}


@pytest.mark.parametrize("kind", POSITIVE)
def test_positive_corpus(kind):
    value = copy.deepcopy(POSITIVE[kind])
    assert VALIDATORS[kind](value, "input") == value


@pytest.mark.parametrize(
    "vector", CORPUS["negative"], ids=lambda vector: vector["name"]
)
def test_negative_corpus(vector):
    with pytest.raises(api.ConfigError):
        VALIDATORS[vector["validator"]](vector["value"], "input")


def test_publication_ack_matches_exact_saved_utf8_bytes():
    wrapper = POSITIVE["snapshot_output"]
    assert sdk.parse_directory_snapshot(wrapper) == POSITIVE["snapshot_body"]
    assert sdk.directory_snapshot_ack(wrapper) == POSITIVE["ack"]
    raw = "\n" + wrapper["snapshot_json"] + "\n"
    changed = {
        "snapshot_json": raw,
        "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }
    assert sdk.parse_directory_snapshot(changed) == POSITIVE["snapshot_body"]
    assert (
        sdk.directory_snapshot_ack(changed)["snapshot_sha256"]
        != POSITIVE["ack"]["snapshot_sha256"]
    )


@pytest.mark.parametrize(
    "raw", ['{"format":1,"format":2}', '{"format":NaN}', '"\\ud800"', "[" * 2000]
)
def test_raw_json_refusals(raw):
    wrapper = {
        "snapshot_json": raw,
        "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }
    with pytest.raises(api.ConfigError):
        sdk.parse_directory_snapshot(wrapper)


def test_size_and_reference_caps_are_not_silent_truncation():
    raw = POSITIVE["snapshot_output"]["snapshot_json"] + " " * sdk.DIRECTORY_MAX_BYTES
    with pytest.raises(api.ConfigError):
        sdk.parse_directory_snapshot(
            {
                "snapshot_json": raw,
                "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            }
        )
    refs = [
        {"provider_instance_id": "assistant", "conversation_id": "chat-" + str(index)}
        for index in range(513)
    ]
    with pytest.raises(api.ConfigError):
        sdk.validate_assistant_directory_check_input(
            {"conversation_refs": refs}, "input"
        )


def test_duplicate_keys_cannot_hide_a_different_snapshot_value():
    raw = '{"format":"foreign",' + POSITIVE["snapshot_output"]["snapshot_json"][1:]
    with pytest.raises(api.ConfigError):
        sdk.parse_directory_snapshot(
            {
                "snapshot_json": raw,
                "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            }
        )


def test_escaped_surrogate_is_not_a_utf8_directory_title():
    body = copy.deepcopy(POSITIVE["snapshot_body"])
    body["directory"]["conversations"][0]["title"] = "\ud800"
    raw = json.dumps(body, ensure_ascii=True)
    with pytest.raises(api.ConfigError):
        sdk.parse_directory_snapshot(
            {
                "snapshot_json": raw,
                "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            }
        )


@pytest.mark.parametrize("missing", [["foreign"], ["main", "chat-a"]])
@pytest.mark.asyncio
async def test_directory_client_rejects_foreign_or_reordered_missing_refs(missing):
    async def caller(payload, context):
        return dict(POSITIVE["check_output"], missing_conversation_ids=missing)

    with pytest.raises(api.ServiceError, match="другому каталогу") as caught:
        await sdk.AssistantDirectoryClient(caller).check(POSITIVE["check_input"])
    assert caught.value.code == "directory_protocol_error"


@pytest.mark.asyncio
async def test_directory_client_pins_provider_even_on_empty_check():
    async def caller(payload, context):
        return dict(POSITIVE["check_output"], provider_instance_id="foreign")

    with pytest.raises(api.ServiceError) as caught:
        await sdk.AssistantDirectoryClient(caller, expected_provider="assistant").check(
            {"conversation_refs": []}
        )
    assert caught.value.code == "directory_protocol_error"


@pytest.mark.asyncio
async def test_directory_client_refuses_foreign_input_before_dispatch():
    calls = []

    async def caller(payload, context):
        calls.append(payload)
        return POSITIVE["check_output"]

    with pytest.raises(api.ServiceError) as caught:
        await sdk.AssistantDirectoryClient(caller, expected_provider="foreign").check(
            POSITIVE["check_input"]
        )
    assert caught.value.code == "bad_request"
    assert calls == []


@pytest.mark.parametrize("kind,field", [("enrich", "blocks"), ("tools", "tools")])
def test_capability_output_is_json(kind, field):
    value = copy.deepcopy(POSITIVE[kind])
    if kind == "enrich":
        value[field][0]["text"] = "\ud800"
    else:
        value[field][0]["input_schema"]["unknown"] = object()
    with pytest.raises(api.ConfigError):
        VALIDATORS[kind](value, "output")


@pytest.mark.asyncio
async def test_clients_validate_before_dispatch_and_preserve_cancellation():
    calls = []

    async def caller(payload, context):
        calls.append(payload)
        raise asyncio.CancelledError

    with pytest.raises(api.ServiceError) as caught:
        await sdk.AssistantDirectoryClient(caller).check(
            {"conversation_refs": [], "authority": "foreign"}
        )
    assert caught.value.code == "bad_request"
    assert calls == []
    with pytest.raises(asyncio.CancelledError):
        await sdk.WorkspaceDirectoryClient(caller).snapshot({})
    assert calls == [{}]


@pytest.mark.asyncio
async def test_enrichment_client_checks_shared_character_limit():
    async def caller(payload, context):
        return copy.deepcopy(POSITIVE["enrich"])

    request = {
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "main",
        },
        "turn_id": "turn-a",
        "query": "Hello",
        "max_chars": 1,
    }
    with pytest.raises(api.ServiceError) as caught:
        await sdk.AssistantEnrichmentClient(caller).collect(request)
    assert caught.value.code == "assistant_context_error"


@pytest.mark.asyncio
async def test_v2_client_does_not_change_v1_call_payload():
    calls = []

    async def listed(payload, context):
        calls.append(payload)
        return copy.deepcopy(POSITIVE["tools"])

    async def called(payload, context):
        calls.append(payload)
        return {"status": "error", "code": "unavailable", "message": "Unavailable"}

    client = sdk.ToolsV2Client(listed, called)
    assert await client.list_v2(None) == POSITIVE["tools"]
    result = await client.call_v1("work_report_start", {}, "call-a", None)
    assert result["code"] == "unavailable"
    assert calls == [
        {"invocation_context": None},
        {
            "name": "work_report_start",
            "arguments": {},
            "tool_call_id": "call-a",
            "invocation_context": None,
        },
    ]


def test_metadata_and_export_snapshot_are_coherent():
    snapshot = json.loads(
        (Path(__file__).parent / "data/availability-exports.json").read_text()
    )
    assert (
        api.__version__
        == importlib.metadata.version("serafima-plugin-api")
        == snapshot["api_version"]
    )
    assert (
        sdk.__version__
        == importlib.metadata.version("serafima-plugin-sdk")
        == snapshot["sdk_version"]
    )
    assert sorted(api.__all__) == snapshot["api"]
    assert sorted(sdk.__all__) == snapshot["sdk"]
    for module, names in [(api, snapshot["api"]), (sdk, snapshot["sdk"])]:
        assert all(hasattr(module, name) for name in names)
    dependency = next(
        Requirement(raw)
        for raw in importlib.metadata.requires("serafima-plugin-sdk")
        if Requirement(raw).name == "serafima-plugin-api"
    )
    assert api.__version__ in dependency.specifier
    assert "0.1.0" not in dependency.specifier
