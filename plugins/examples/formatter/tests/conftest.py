from __future__ import annotations

import pytest
from serafima_plugin_api import JsonObject, PackageIdentity, identify_package
from serafima_plugin_sdk import PluginHarness

DISTRIBUTION = "serafima-example-formatter"
ROOT_PACKAGE = "serafima_example_formatter"
INSTANCE_ID = "formatter"


@pytest.fixture(scope="session")
def artifact() -> PackageIdentity:
    return identify_package(DISTRIBUTION, ROOT_PACKAGE)


def command_envelope(
    harness: PluginHarness,
    request_id: str = "r1",
    case: str = "upper",
    expected: str = "s1",
    **overrides: object,
) -> JsonObject:
    snapshot = harness.snapshot()
    envelope: JsonObject = {
        "request_id": request_id,
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_id": INSTANCE_ID,
        "command_id": "set_case",
        "input": {"case": case},
        "expected_resource_revision": expected,
    }
    envelope.update(overrides)
    return envelope


def query_envelope(
    harness: PluginHarness, query_id: str, input_data: JsonObject
) -> JsonObject:
    snapshot = harness.snapshot()
    return {
        "request_id": "r1",
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_id": INSTANCE_ID,
        "query_id": query_id,
        "input": input_data,
    }
