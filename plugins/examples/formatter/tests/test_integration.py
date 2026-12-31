import dataclasses
from pathlib import Path

import pytest
from serafima_plugin_api import (
    CallContext,
    CompositionSnapshot,
    ConfigError,
    PackageIdentity,
    ServiceError,
    ServiceRef,
    read_package_resource,
)
from serafima_plugin_sdk import (
    CatalogAdapter,
    PluginHarness,
    assert_error,
    assert_result,
)
from serafima_plugin_sdk.contracts.docs import UiTarget

from conftest import command_envelope, query_envelope
import serafima_example_formatter.plugin as plugin_module
from serafima_example_formatter.plugin import create

pytestmark = pytest.mark.asyncio

FORMAT = "example.formatter.format.v0"
SET_CASE = "example.formatter.settings.set_case.v0"
PLUGIN_ID = "example.text.formatter"


async def test_format_uses_new_setting_after_command(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        read = assert_result(
            await harness.query(query_envelope(harness, "settings", {})), "r1"
        )
        assert read == {"case": "preserve", "resource_revision": "s1"}
        receipt = assert_result(await harness.command(command_envelope(harness)), "r1")
        assert receipt["resource_revision"] == "s2"
        result = await harness.invoke(FORMAT, {"text": " Привет, Мир!\n"})
        assert result == {
            "text": "ПРИВЕТ, МИР!",
            "case": "upper",
            "settings_revision": "s2",
        }


async def test_lost_answer_found_through_request_query(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        saved = await harness.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
        found = assert_result(
            await harness.query(
                query_envelope(harness, "request", {"request_id": "r1"})
            ),
            "r1",
        )
        assert found == {"status": "done", "receipt": saved}


async def test_command_envelope_errors(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        stale = assert_error(
            await harness.command(command_envelope(harness, expected="s9")),
            "r1",
            "stale_revision",
        )
        assert stale["details"] == {"current_resource_revision": "s1"}
        assert_error(
            await harness.command(
                command_envelope(harness, expected="s1", case="middle")
            ),
            "r1",
            "bad_request",
        )


async def test_stale_envelope_rejected_before_writer(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        assert_error(
            await harness.command(command_envelope(harness, host_epoch="old")),
            "r1",
            "stale_host_epoch",
        )
        assert_error(
            await harness.command(command_envelope(harness, catalog_revision="old")),
            "r1",
            "stale_catalog_revision",
        )
        assert await harness.invoke("example.formatter.settings.read.v0", {}) == {
            "case": "preserve",
            "resource_revision": "s1",
        }
        assert await harness.invoke(
            "example.formatter.requests.read.v0", {"request_id": "r1"}
        ) == {"status": "not_recorded"}


def _factory_with_broken(contribution_kind, change):
    def factory(config, env):
        plugin = create(config, env)
        return _break_contribution(plugin, contribution_kind, change)

    return factory


def _break_contribution(plugin, contribution_kind, change):
    broken = tuple(
        (
            dataclasses.replace(item, **change(item))
            if item.kind == contribution_kind
            else item
        )
        for item in plugin.contributions
    )
    plugin.contributions = broken
    return plugin


async def test_broken_view_reference_rejected_before_open(tmp_path, artifact):
    def change(item):
        return {"ui_targets": (UiTarget(view_id="ghost", field_id="case"),)}

    with pytest.raises(ConfigError, match="view"):
        async with PluginHarness(
            _factory_with_broken("self.docs", change),
            {},
            "formatter",
            tmp_path / "state",
            artifact,
        ):
            pass
    assert not (tmp_path / "state" / "formatter.sqlite3").exists()


async def test_broken_service_reference_rejected_before_open(tmp_path, artifact):
    def change(item):
        return {"service_contracts": ("example.ghost.v0",)}

    with pytest.raises(ConfigError, match="service ref"):
        async with PluginHarness(
            _factory_with_broken("settings.schema", change),
            {},
            "formatter",
            tmp_path / "state",
            artifact,
        ):
            pass
    assert not (tmp_path / "state" / "formatter.sqlite3").exists()


async def test_broken_resource_reference_rejected_before_open(
    tmp_path, artifact, monkeypatch
):
    broken_root = tmp_path / "serafima_example_formatter_broken"
    (broken_root / "resources" / "docs" / "usage").mkdir(parents=True)
    (broken_root / "__init__.py").write_text("")
    package_dir = Path(plugin_module.__file__).parent
    original = (package_dir / "resources" / "contributions.toml").read_text(
        encoding="utf-8"
    )
    broken = original.replace(
        'package = "serafima_example_formatter"',
        'package = "serafima_example_formatter_broken"',
    ).replace(
        'path = "resources/docs/usage/basics.md"',
        'path = "resources/docs/usage/missing.md"',
    )
    assert broken != original
    (broken_root / "resources" / "contributions-broken.toml").write_text(
        broken, encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(plugin_module, "_PACKAGE", "serafima_example_formatter_broken")
    monkeypatch.setattr(
        plugin_module, "_MANIFEST", "resources/contributions-broken.toml"
    )
    owner = dataclasses.replace(
        artifact, root_package="serafima_example_formatter_broken"
    )
    with pytest.raises(ConfigError, match="ресурс не найден"):
        async with PluginHarness(create, {}, "formatter", tmp_path / "state", owner):
            pass
    assert not (tmp_path / "state" / "formatter.sqlite3").exists()


async def test_restart_keeps_state_and_receipts(tmp_path, artifact):
    state_dir = tmp_path / "state"
    async with PluginHarness(create, {}, "formatter", state_dir, artifact) as first:
        saved = await first.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
    async with PluginHarness(create, {}, "formatter", state_dir, artifact) as second:
        assert await second.invoke("example.formatter.settings.read.v0", {}) == {
            "case": "upper",
            "resource_revision": "s2",
        }
        found = await second.invoke(
            "example.formatter.requests.read.v0", {"request_id": "r1"}
        )
        assert found == {"status": "done", "receipt": saved}
        history = await second.invoke(
            "example.formatter.settings.history.v0", {"limit": 10}
        )
        assert [change["request_id"] for change in history["changes"]] == ["r1"]


async def test_restart_rejects_old_envelope_then_applies_r2(tmp_path, artifact):
    state_dir = tmp_path / "state"
    async with PluginHarness(create, {}, "formatter", state_dir, artifact) as first:
        assert_result(await first.command(command_envelope(first)), "r1")
        from_first = command_envelope(first, "r2", "lower", "s2")
    async with PluginHarness(create, {}, "formatter", state_dir, artifact) as second:
        assert_error(await second.command(from_first), "r2", "stale_host_epoch")
        receipt = assert_result(
            await second.command(command_envelope(second, "r2", "lower", "s2")),
            "r2",
        )
        assert receipt == {
            "request_id": "r2",
            "command_id": "set_case",
            "input": {"case": "lower"},
            "before_revision": "s2",
            "resource_revision": "s3",
            "changed": True,
            "result": {"case": "lower"},
        }
        assert await second.invoke("example.formatter.settings.read.v0", {}) == {
            "case": "lower",
            "resource_revision": "s3",
        }
        history = await second.invoke(
            "example.formatter.settings.history.v0", {"limit": 10}
        )
        assert [change["request_id"] for change in history["changes"]] == ["r2", "r1"]


async def _deny(ref: ServiceRef, payload: dict, context: CallContext | None) -> dict:
    raise AssertionError("отключённый экземпляр не должен вызываться")


async def test_disabled_instance_missing_from_catalog(tmp_path, artifact):
    state_dir = tmp_path / "state"
    async with PluginHarness(create, {}, "formatter", state_dir, artifact) as harness:
        assert (state_dir / "formatter.sqlite3").is_file()
        data = harness.snapshot().to_json()
        assert len(data["instances"]) == 1
        disabled = CompositionSnapshot(data["host_epoch"], data["revision"], [])
        adapter = CatalogAdapter(disabled, _deny, read_package_resource)
        assert await adapter.docs_catalog() == {"documents": []}
        assert_error(
            await adapter.query(query_envelope(harness, "settings", {})),
            "r1",
            "unavailable",
        )
        assert_error(
            await adapter.command(command_envelope(harness)), "r1", "unavailable"
        )
        with pytest.raises(ServiceError, match="справка не найдена"):
            await adapter.docs_read(f"{PLUGIN_ID}:usage", "case")


async def test_two_instances_are_independent(tmp_path, artifact):
    async with (
        PluginHarness(create, {}, "formatter", tmp_path / "first", artifact) as first,
        PluginHarness(create, {}, "formatter", tmp_path / "second", artifact) as second,
    ):
        await first.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
        assert await second.invoke("example.formatter.settings.read.v0", {}) == {
            "case": "preserve",
            "resource_revision": "s1",
        }


async def test_docs_read_real_resource(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        catalog = await harness.docs_catalog()
        assert catalog["documents"][0]["doc_id"] == f"{PLUGIN_ID}:usage"
        doc = await harness.docs_read("usage", "case")
        assert doc["doc_id"] == f"{PLUGIN_ID}:usage"
        assert doc["section_id"] == "case"
        assert "Сохранить" in doc["text"]
        assert len(doc["resource_sha256"]) == 64


async def test_factory_rejects_unknown_config(tmp_path, artifact: PackageIdentity):
    with pytest.raises(ConfigError, match="config"):
        async with PluginHarness(
            create, {"case": "upper"}, "formatter", tmp_path / "state", artifact
        ):
            pass
    with pytest.raises(ConfigError, match="config"):
        async with PluginHarness(
            create, "formatter", "formatter", tmp_path / "state", artifact
        ):
            pass
