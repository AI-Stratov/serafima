import pytest
import pytest_asyncio

from _stubs import StubCaller
from conftest import query_envelope
from serafima_plugin_api import ConfigError
from serafima_plugin_sdk import (
    CatalogAdapter,
    PluginHarness,
    assert_error,
    assert_result,
)

pytestmark = pytest.mark.asyncio

_EXTRA_QUERY = {
    "id": "ui_stats",
    "service": {"contract": "example.formatter.settings.read.v0"},
    "input_schema": {
        "type": "object",
        "required": [],
        "additionalProperties": False,
        "properties": {},
    },
}


@pytest_asyncio.fixture
async def harness(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as opened:
        yield opened


async def test_extra_query_dispatches_through_caller(harness) -> None:
    stub = StubCaller({"example.formatter.settings.read.v0": {"case": "preserve"}})
    adapter = CatalogAdapter(
        harness.snapshot(), stub, extra_queries={"formatter": [_EXTRA_QUERY]}
    )
    envelope = query_envelope(harness, query_id="ui_stats", input={})
    assert_result(await adapter.query(envelope), "r1")
    assert stub.calls[0].ref.contract == "example.formatter.settings.read.v0"
    assert stub.calls[0].payload == {}


async def test_extra_query_validates_input_by_own_schema(harness) -> None:
    schema_query = {
        **_EXTRA_QUERY,
        "input_schema": {
            "type": "object",
            "required": ["limit"],
            "additionalProperties": False,
            "properties": {"limit": {"type": "integer", "minimum": 1}},
        },
    }
    adapter = CatalogAdapter(
        harness.snapshot(), StubCaller(), extra_queries={"formatter": [schema_query]}
    )
    envelope = query_envelope(harness, query_id="ui_stats", input={"limit": 0})
    assert_error(await adapter.query(envelope), "r1", "bad_request")


async def test_extra_query_rejects_duplicate_of_catalog_query(harness) -> None:
    duplicate = {**_EXTRA_QUERY, "id": "history"}
    with pytest.raises(ConfigError, match="query id повторяется: history"):
        CatalogAdapter(
            harness.snapshot(), StubCaller(), extra_queries={"formatter": [duplicate]}
        )


async def test_extra_query_rejects_duplicate_inside_extras(harness) -> None:
    with pytest.raises(ConfigError, match="query id повторяется: ui_stats"):
        CatalogAdapter(
            harness.snapshot(),
            StubCaller(),
            extra_queries={"formatter": [_EXTRA_QUERY, dict(_EXTRA_QUERY)]},
        )


async def test_extra_query_rejects_unpublished_contract(harness) -> None:
    missing = {**_EXTRA_QUERY, "service": {"contract": "example.formatter.missing.v0"}}
    with pytest.raises(ConfigError, match="не публикует ServiceRef"):
        CatalogAdapter(
            harness.snapshot(), StubCaller(), extra_queries={"formatter": [missing]}
        )


async def test_extra_query_rejects_unknown_instance(harness) -> None:
    with pytest.raises(ConfigError, match="экземпляр не найден: other"):
        CatalogAdapter(
            harness.snapshot(), StubCaller(), extra_queries={"other": [_EXTRA_QUERY]}
        )


async def test_unknown_query_id_rejected_with_extras(harness) -> None:
    adapter = CatalogAdapter(
        harness.snapshot(), StubCaller(), extra_queries={"formatter": [_EXTRA_QUERY]}
    )
    envelope = query_envelope(harness, query_id="absent")
    assert_error(await adapter.query(envelope), "r1", "unsupported")
