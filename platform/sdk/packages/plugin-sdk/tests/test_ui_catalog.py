import copy
import hashlib
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from serafima_plugin_api import CompositionSnapshot, ConfigError
from serafima_plugin_sdk import PluginHarness, compile_ui_catalog

pytestmark = pytest.mark.asyncio

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "ui-package-vectors.json").read_text(
        encoding="utf-8"
    )
)


def _vector(vector_id: str) -> dict:
    return next(item for item in VECTORS["producer_hashes"] if item["id"] == vector_id)


def _canonical(value: dict) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


@asynccontextmanager
async def _formatter(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        yield harness


def _surface_contribution() -> dict:
    return {
        "local_id": "tasks",
        "kind": "ui.surface",
        "contract_version": "v1",
        "payload": {
            "title": "Задачи",
            "context_contract": "example.formatter.context.v0",
            "presentation": "route",
            "content": {
                "type": "component",
                "module_id": "tasks_view",
                "export_id": "TasksView",
                "props_contract": "example.formatter.context.v0",
            },
            "help_ref": {
                "kind": "self.docs",
                "local_id": "usage",
                "section_id": "case",
            },
        },
        "resources": [],
        "service_contracts": [],
        "services": {},
    }


def _query_contribution(base: dict) -> dict:
    services = {
        contract: service
        for entry in base["contributions"]
        for contract, service in entry["services"].items()
        if contract == "example.formatter.settings.history.v0"
    }
    return {
        "local_id": "history_ui",
        "kind": "ui.query",
        "contract_version": "v1",
        "payload": {
            "service": {"contract": "example.formatter.settings.history.v0"},
            "input_schema": {
                "type": "object",
                "properties": {"request_id": {"type": "string"}},
                "required": ["request_id"],
                "additionalProperties": False,
            },
        },
        "resources": [],
        "service_contracts": list(services),
        "services": services,
    }


async def test_formatter_definition_hash(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        core = compile_ui_catalog(harness.snapshot(), ["formatter"])
    expected = _vector("formatter-definition")
    row = next(
        item for item in core.command_definitions if item["command_id"] == "set_case"
    )
    assert row["instance_id"] == "formatter"
    assert row["definition_sha256"] == expected["sha256"]


async def test_float_unicode_definition_hash(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        instance = base["instances"][0]
        for entry in instance["contributions"]:
            if entry["local_id"] == "set_case":
                entry["payload"]["title"] = "Настройка Ω\n2"
                entry["payload"]["input_schema"]["properties"]["limit"] = {
                    "type": "number",
                    "maximum": 1.0,
                }
        snapshot = CompositionSnapshot(base["host_epoch"], base["revision"], [instance])
        core = compile_ui_catalog(snapshot, ["formatter"])
    expected = _vector("float-unicode-definition")
    row = next(
        item for item in core.command_definitions if item["command_id"] == "set_case"
    )
    assert row["definition_sha256"] == expected["sha256"]


async def test_empty_ui_catalog_core_hash() -> None:
    snapshot = CompositionSnapshot("epoch-1", "f" * 64, [])
    core = compile_ui_catalog(snapshot, [])
    expected = _vector("empty-ui-catalog-core")
    assert _canonical(core.body()) == expected["canonical_text"].encode("utf-8")
    assert len(_canonical(core.body())) == expected["byte_count"]
    assert hashlib.sha256(_canonical(core.body())).hexdigest() == expected["sha256"]
    assert core.ui_catalog_revision == expected["sha256"]
    assert core.to_json()["ui_catalog_revision"] == expected["sha256"]


async def test_projection_from_snapshot(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        instance = base["instances"][0]
        instance["contributions"].append(_surface_contribution())
        instance["contributions"].append(_query_contribution(instance))
        snapshot = CompositionSnapshot(base["host_epoch"], base["revision"], [instance])
        core = compile_ui_catalog(snapshot, ["formatter"])
    assert [row["kind"] for row in core.declarations] == ["ui.surface"]
    assert core.declarations[0]["owner_instance_id"] == "formatter"
    assert core.declarations[0]["local_id"] == "tasks"
    assert core.ui_queries[0]["local_id"] == "history_ui"
    assert core.ui_queries[0]["instance_id"] == "formatter"
    assert core.help_targets == (
        {
            "doc_id": "example.text.formatter:usage",
            "section_id": "case",
            "instance_id": "formatter",
            "ui_ref": {"kind": "surface", "local_id": "tasks"},
        },
    )
    commands = core.k_catalog["commands"]
    documents = core.k_catalog["documents"]
    assert isinstance(commands, list) and isinstance(commands[0], dict)
    assert isinstance(documents, list) and isinstance(documents[0], dict)
    assert commands[0]["local_id"] == "set_case"
    assert documents[0]["doc_id"] == "example.text.formatter:usage"
    assert core.diagnostics == ()
    assert core.body()["ui_api"] == "1"


async def test_scope_filters_snapshot_before_hash(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        base = harness.snapshot().to_json()
        second = copy.deepcopy(base["instances"][0])
        second["instance_id"] = "formatter_2"
        for entry in second["contributions"]:
            entry["services"] = {
                contract: {**service, "instance_id": "formatter_2"}
                for contract, service in entry["services"].items()
            }
        both = CompositionSnapshot(
            base["host_epoch"], base["revision"], [base["instances"][0], second]
        )
        only = CompositionSnapshot(
            base["host_epoch"], base["revision"], [base["instances"][0]]
        )
        scoped = compile_ui_catalog(both, ["formatter"])
        direct = compile_ui_catalog(only, ["formatter"])
    assert scoped.ui_catalog_revision == direct.ui_catalog_revision
    assert scoped.instance_ids == ("formatter",)
    assert scoped.to_json()["instance_ids"] == ["formatter"]
    assert scoped.body() == direct.body()


async def test_revision_stable_and_scope_sensitive(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        snapshot = harness.snapshot()
        first = compile_ui_catalog(snapshot, ["formatter"])
        second = compile_ui_catalog(snapshot, ["formatter"])
    assert first == second
    with pytest.raises(ConfigError, match="экземпляр не найден: other"):
        compile_ui_catalog(snapshot, ["other"])


async def test_duplicate_instance_ids_rejected(formatter_factory, tmp_path) -> None:
    async with _formatter(formatter_factory, tmp_path) as harness:
        with pytest.raises(ConfigError, match="instance_ids повторяются"):
            compile_ui_catalog(harness.snapshot(), ["formatter", "formatter"])
