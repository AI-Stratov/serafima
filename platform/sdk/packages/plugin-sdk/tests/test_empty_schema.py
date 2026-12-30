"""Empty schema leaves permit JSON without weakening surrounding contracts."""

from copy import deepcopy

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


@pytest_asyncio.fixture
async def harness(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as opened:
        yield opened


def adapter(harness, leaf):
    stub = StubCaller({"example.formatter.settings.read.v0": {"accepted": True}})
    query = {
        "id": "empty_leaf",
        "service": {"contract": "example.formatter.settings.read.v0"},
        "input_schema": {
            "type": "object",
            "properties": {
                "value": leaf,
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["value", "limit"],
            "additionalProperties": False,
        },
    }
    return (
        CatalogAdapter(harness.snapshot(), stub, extra_queries={"formatter": [query]}),
        stub,
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        False,
        3,
        1.5,
        "text",
        [],
        [None, True, {"nested": "value"}],
        {},
        {"action": {"kind": "conversation_create", "project_id": None}},
    ],
)
async def test_empty_leaf_dispatches_each_json_kind_and_preserves_payload(
    harness, value
):
    bridge, caller = adapter(harness, {})
    payload = {"value": value, "limit": 20}
    captured = deepcopy(payload)
    assert_result(
        await bridge.query(
            query_envelope(harness, query_id="empty_leaf", input=payload)
        ),
        "r1",
    )
    assert caller.calls[0].payload == captured
    if isinstance(value, dict):
        value["mutated"] = True
    if isinstance(value, list):
        value.append("mutated")
    assert caller.calls[0].payload == captured


@pytest.mark.parametrize(
    "payload",
    [
        {"value": None, "limit": 20, "unknown": 1},
        {"limit": 20},
        {"value": None, "limit": True},
        {"value": None, "limit": 0},
        {"value": None, "limit": 51},
    ],
)
async def test_empty_leaf_keeps_parent_closed_required_and_typed_neighbors(
    harness, payload
):
    bridge, caller = adapter(harness, {})
    assert_error(
        await bridge.query(
            query_envelope(harness, query_id="empty_leaf", input=payload)
        ),
        "r1",
        "bad_request",
    )
    assert caller.calls == []


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "unknown"},
        {"enum": ["allowed"]},
        {"minLength": 1},
        {"properties": {"nested": {}}},
    ],
)
async def test_untyped_constraints_and_unknown_types_do_not_become_unrestricted(
    harness, schema
):
    bridge, caller = adapter(harness, schema)
    assert_error(
        await bridge.query(
            query_envelope(
                harness, query_id="empty_leaf", input={"value": None, "limit": 20}
            )
        ),
        "r1",
        "bad_request",
    )
    assert caller.calls == []


@pytest.mark.parametrize(
    "schema",
    [
        {"oneOf": [{"type": "null"}]},
        {"type": None},
        {"type": ["null", "string"]},
        False,
    ],
)
async def test_unsupported_schema_forms_are_rejected_at_catalog_compilation(
    harness, schema
):
    with pytest.raises(ConfigError):
        adapter(harness, schema)


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), object(), (1, 2), {1: "not a JSON key"}]
)
async def test_empty_leaf_never_dispatches_non_json_values(harness, value):
    bridge, caller = adapter(harness, {})
    assert_error(
        await bridge.query(
            query_envelope(
                harness, query_id="empty_leaf", input={"value": value, "limit": 20}
            )
        ),
        "r1",
        "bad_request",
    )
    assert caller.calls == []
