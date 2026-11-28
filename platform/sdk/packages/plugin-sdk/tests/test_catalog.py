import copy
from contextlib import asynccontextmanager

import pytest

from conftest import PLUGIN_ID
from serafima_plugin_api import CompositionSnapshot, ConfigError
from serafima_plugin_sdk import PluginHarness, compile_catalog

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def _formatter(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        yield harness


def _second_instance(base):
    second = copy.deepcopy(base["instances"][0])
    second["instance_id"] = "formatter_2"
    for entry in second["contributions"]:
        entry["services"] = {
            contract: {**service, "instance_id": "formatter_2"}
            for contract, service in entry["services"].items()
        }
    return second


async def test_two_instances_share_one_document(formatter_factory, tmp_path):
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        snapshot = CompositionSnapshot(
            base["host_epoch"],
            base["revision"],
            [base["instances"][0], _second_instance(base)],
        )
        catalog = compile_catalog(snapshot)
        assert list(catalog.docs) == [f"{PLUGIN_ID}:usage"]
        doc = catalog.docs[f"{PLUGIN_ID}:usage"]
        assert doc.instance_ids == ("formatter", "formatter_2")
        assert doc.targets_by_instance == {
            "formatter": ({"view_id": f"{PLUGIN_ID}:settings", "field_id": "case"},),
            "formatter_2": ({"view_id": f"{PLUGIN_ID}:settings", "field_id": "case"},),
        }


async def test_plugin_id_conflict_rejected(formatter_factory, tmp_path):
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        second = _second_instance(base)
        second["artifact"] = {**second["artifact"], "distribution": "other.dist"}
        with pytest.raises(ConfigError, match="plugin_id"):
            compile_catalog(
                CompositionSnapshot(
                    base["host_epoch"], base["revision"], [base["instances"][0], second]
                )
            )


async def test_unknown_kind_not_interpreted(formatter_factory, tmp_path):
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        base["instances"][0]["contributions"].append(
            {
                "local_id": "widget",
                "kind": "widget",
                "contract_version": "v0",
                "payload": {"any": 1},
                "resources": [],
                "service_contracts": [],
                "services": {},
            }
        )
        catalog = compile_catalog(harness.snapshot())
    instance = catalog.instances["formatter"]
    assert all(item.local_id != "widget" for item in instance.contributions)
    assert set(instance.queries) == {"settings", "request", "history"}
    assert set(instance.commands) == {"set_case"}


async def test_services_are_published_refs(formatter_factory, tmp_path):
    async with _formatter(formatter_factory, tmp_path) as harness:
        snapshot = harness.snapshot()
        instance = compile_catalog(snapshot).instances["formatter"]
    ref = instance.services["example.formatter.settings.read.v0"]
    assert ref.instance_id == "formatter"
    assert ref.host_epoch == snapshot.host_epoch
    assert ref.catalog_revision == snapshot.revision
