import hashlib

import pytest
import pytest_asyncio

from _stubs import StubCaller
from conftest import PLUGIN_ID, command_envelope, query_envelope
from serafima_plugin_api import CompositionSnapshot, ServiceError
from serafima_plugin_sdk import (
    CatalogAdapter,
    PluginHarness,
    assert_error,
    assert_result,
)

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def harness(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as opened:
        yield opened


def _adapter(harness, stub=None):
    return CatalogAdapter(harness.snapshot(), stub or StubCaller())


async def test_query_calls_service_through_caller(harness):
    stub = StubCaller(
        {
            "example.formatter.settings.read.v0": {
                "case": "preserve",
                "resource_revision": "s1",
            }
        }
    )
    result = assert_result(
        await _adapter(harness, stub).query(query_envelope(harness)), "r1"
    )
    assert result == {"case": "preserve", "resource_revision": "s1"}
    call = stub.calls[0]
    assert call.ref.contract == "example.formatter.settings.read.v0"
    assert call.ref.instance_id == "formatter"
    assert call.ref.host_epoch == harness.snapshot().host_epoch
    assert call.ref.catalog_revision == harness.snapshot().revision
    assert call.payload == {}


async def test_query_passes_input_only(harness):
    stub = StubCaller(
        {"example.formatter.requests.read.v0": {"status": "not_recorded"}}
    )
    envelope = query_envelope(
        harness, query_id="request", input={"request_id": "cmd-1"}
    )
    assert_result(await _adapter(harness, stub).query(envelope), "r1")
    assert stub.calls[0].payload == {"request_id": "cmd-1"}


async def test_query_isolates_nested_input_from_envelope(harness):
    stub = StubCaller({"example.formatter.settings.history.v0": {"changes": []}})
    base = harness.snapshot().to_json()
    instance = base["instances"][0]
    for entry in instance["contributions"]:
        if entry["local_id"] == "case":
            schema = entry["payload"]["history_query"]["input_schema"]
            schema["properties"]["trail"] = {"type": "array"}
    snapshot = CompositionSnapshot(base["host_epoch"], base["revision"], [instance])
    envelope = {
        "request_id": "r1",
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_id": "formatter",
        "query_id": "history",
        "input": {"limit": 1, "trail": [1, 2]},
    }
    assert_result(await CatalogAdapter(snapshot, stub).query(envelope), "r1")
    captured = stub.calls[0].payload
    envelope["input"]["trail"].append(99)
    assert captured["trail"] == [1, 2]


async def test_command_passes_request_id_and_revision(harness):
    stub = StubCaller(
        {
            "example.formatter.settings.set_case.v0": {
                "request_id": "r1",
                "case": "upper",
                "resource_revision": "s2",
            }
        }
    )
    result = assert_result(
        await _adapter(harness, stub).command(command_envelope(harness)), "r1"
    )
    assert result == {"request_id": "r1", "case": "upper", "resource_revision": "s2"}
    assert stub.calls[0].payload == {
        "case": "upper",
        "request_id": "r1",
        "expected_resource_revision": "s1",
    }


async def test_form_rejects_unknown_field(harness):
    assert_error(
        await _adapter(harness).query(query_envelope(harness, extra=1)),
        "r1",
        "bad_request",
    )


async def test_form_rejects_missing_field(harness):
    envelope = query_envelope(harness)
    del envelope["input"]
    assert_error(await _adapter(harness).query(envelope), "r1", "bad_request")


async def test_form_rejects_non_dict(harness):
    assert_error(await _adapter(harness).query("nope"), None, "bad_request")


@pytest.mark.parametrize("request_id", ["", "r" * 129, 7, None])
async def test_invalid_request_id_is_null(harness, request_id):
    response = await _adapter(harness).query(
        query_envelope(harness, request_id=request_id)
    )
    assert_error(response, None, "bad_request")


async def test_command_form_requires_revision(harness):
    envelope = command_envelope(harness)
    del envelope["expected_resource_revision"]
    assert_error(await _adapter(harness).command(envelope), "r1", "bad_request")


async def test_epoch_checked_before_revision(harness):
    envelope = query_envelope(harness, host_epoch="old", catalog_revision="old")
    assert_error(await _adapter(harness).query(envelope), "r1", "stale_host_epoch")


async def test_revision_checked_before_instance(harness):
    envelope = query_envelope(harness, catalog_revision="old", instance_id="ghost")
    assert_error(
        await _adapter(harness).query(envelope), "r1", "stale_catalog_revision"
    )


async def test_instance_checked_before_query_id(harness):
    envelope = query_envelope(harness, instance_id="ghost", query_id="ghost")
    assert_error(await _adapter(harness).query(envelope), "r1", "unavailable")


async def test_unknown_query_unsupported(harness):
    envelope = query_envelope(harness, query_id="ghost")
    assert_error(await _adapter(harness).query(envelope), "r1", "unsupported")


async def test_unknown_command_unsupported(harness):
    envelope = command_envelope(harness, command_id="ghost")
    assert_error(await _adapter(harness).command(envelope), "r1", "unsupported")


async def test_query_input_schema_bad_request(harness):
    envelope = query_envelope(harness, input={"x": 1})
    assert_error(await _adapter(harness).query(envelope), "r1", "bad_request")


async def test_command_input_schema_bad_request(harness):
    envelope = command_envelope(harness, input={})
    assert_error(await _adapter(harness).command(envelope), "r1", "bad_request")


async def test_result_and_error_are_mutually_exclusive(harness):
    stub = StubCaller(
        {
            "example.formatter.settings.read.v0": {
                "case": "preserve",
                "resource_revision": "s1",
            }
        }
    )
    ok = await _adapter(harness, stub).query(query_envelope(harness))
    assert set(ok) == {"request_id", "result"}
    bad = await _adapter(harness).query(query_envelope(harness, query_id="ghost"))
    assert set(bad) == {"request_id", "error"}


async def test_subject_error_passes_through(harness):
    stub = StubCaller(
        {
            "example.formatter.settings.set_case.v0": ServiceError(
                "stale_revision",
                "настройка изменилась",
                {"current_resource_revision": "s2"},
            )
        }
    )
    error = assert_error(
        await _adapter(harness, stub).command(command_envelope(harness)),
        "r1",
        "stale_revision",
    )
    assert error["message"] == "настройка изменилась"
    assert error["details"] == {"current_resource_revision": "s2"}


async def test_unexpected_error_becomes_failed(harness):
    class Boom:
        async def __call__(self, ref, payload, context=None):
            raise RuntimeError("boom")

    error = assert_error(
        await _adapter(harness, Boom()).query(query_envelope(harness)), "r1", "failed"
    )
    assert error["message"] == "boom"
    assert error["details"] == {}


async def test_docs_catalog_shape(harness):
    response = await harness.docs_catalog()
    assert response == {
        "documents": [
            {
                "doc_id": f"{PLUGIN_ID}:usage",
                "doc_revision": 1,
                "locale": "ru",
                "title": "Формат текста",
                "summary": "Очистка краёв строки и выбор регистра",
                "sections": [{"section_id": "case", "title": "Регистр"}],
                "instance_ids": ["formatter"],
                "targets_by_instance": {
                    "formatter": [
                        {"view_id": f"{PLUGIN_ID}:settings", "field_id": "case"}
                    ]
                },
            }
        ]
    }


async def test_docs_read_returns_real_resource(harness):
    read = await harness.docs_read("usage", "case")
    assert read == {
        "doc_id": f"{PLUGIN_ID}:usage",
        "section_id": "case",
        "doc_revision": 1,
        "text": "# Формат текста\n\nСправка тестового плагина.\n",
        "resource_sha256": hashlib.sha256(
            "# Формат текста\n\nСправка тестового плагина.\n".encode()
        ).hexdigest(),
        "instance_ids": ["formatter"],
        "host_epoch": harness.snapshot().host_epoch,
        "catalog_revision": harness.snapshot().revision,
    }


async def test_docs_read_unknown_section_unsupported(harness):
    with pytest.raises(ServiceError) as exc:
        await harness.docs_read("usage", "ghost")
    assert exc.value.code == "unsupported"
