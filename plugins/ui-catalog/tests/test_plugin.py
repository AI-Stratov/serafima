import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import compile_ui_catalog

from harness_env import build

pytestmark = pytest.mark.asyncio


def query_envelope(instance_id: str = "formatter", **extra: object) -> dict:
    return {
        "request_id": "r-1",
        "host_epoch": "epoch-test",
        "catalog_revision": "rev-test",
        "instance_id": instance_id,
        "query_id": "history_ui",
        "input": {"request_id": "r-1"},
        **extra,
    }


def command_envelope(instance_id: str = "formatter", **extra: object) -> dict:
    return {
        "request_id": "r-2",
        "host_epoch": "epoch-test",
        "catalog_revision": "rev-test",
        "instance_id": instance_id,
        "command_id": "set_case",
        "expected_resource_revision": "res-1",
        "input": {"case": "upper"},
        **extra,
    }


def docs_input(**extra: object) -> dict:
    return {
        "doc_id": "example.text.formatter:usage",
        "section_id": "case",
        "host_epoch": "epoch-test",
        "catalog_revision": "rev-test",
        **extra,
    }


async def test_read_returns_core_without_server_id(tmp_path) -> None:
    plugin, env = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        read = await plugin._read({}, None)
    finally:
        await plugin.close()
    expected = compile_ui_catalog(env.composition(), ["formatter"])
    assert read == expected.to_json()
    assert "server_id" not in read
    assert read["ui_api"] == "1"
    assert read["instance_ids"] == ["formatter"]


async def test_query_envelope_passthrough(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        response = await plugin._query(query_envelope(), None)
    finally:
        await plugin.close()
    assert response == {
        "request_id": "r-1",
        "error": {
            "code": "not_found",
            "message": "call_ref не поддерживается в тестах",
            "details": {},
        },
    }


async def test_query_out_of_scope_unavailable(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        response = await plugin._query(query_envelope("formatter_2"), None)
        ghost = await plugin._query(query_envelope("ghost"), None)
        malformed = await plugin._query({"host_epoch": "epoch-test"}, None)
    finally:
        await plugin.close()
    assert response["request_id"] == "r-1"
    assert response["error"]["code"] == "unavailable"
    assert response["error"]["message"] == "экземпляр не найден: formatter_2"
    assert ghost["error"]["message"] == "экземпляр не найден: ghost"
    assert malformed["request_id"] is None
    assert malformed["error"]["code"] == "bad_request"
    assert "отсутствуют поля envelope" in malformed["error"]["message"]


async def test_command_envelope_passthrough(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        response = await plugin._command(command_envelope(), None)
        unknown = await plugin._command(command_envelope(command_id="nope"), None)
    finally:
        await plugin.close()
    assert response == {
        "request_id": "r-2",
        "error": {
            "code": "not_found",
            "message": "call_ref не поддерживается в тестах",
            "details": {},
        },
    }
    assert unknown["error"]["code"] == "unsupported"
    assert "command_id не входит в каталог" in unknown["error"]["message"]


async def test_command_out_of_scope_unavailable(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        response = await plugin._command(command_envelope("formatter_2"), None)
    finally:
        await plugin.close()
    assert response == {
        "request_id": "r-2",
        "error": {
            "code": "unavailable",
            "message": "экземпляр не найден: formatter_2",
            "details": {},
        },
    }


async def test_docs_read_scoped_intersection(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        result = await plugin._docs_read(docs_input(), None)
    finally:
        await plugin.close()
    assert result["doc_id"] == "example.text.formatter:usage"
    assert result["section_id"] == "case"
    assert result["doc_revision"] == 1
    assert "serafima.ui-catalog" in result["text"]
    assert result["instance_ids"] == ["formatter"]
    assert "formatter_2" not in canonical_json(result)
    assert result["host_epoch"] == "epoch-test"
    assert result["catalog_revision"] == "rev-test"


async def test_docs_read_rejections(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        with pytest.raises(ServiceError, match="прежней ревизии каталога") as stale:
            await plugin._docs_read(docs_input(catalog_revision="old"), None)
        assert stale.value.code == "stale_catalog_revision"
        with pytest.raises(ServiceError, match="прежнему host_epoch") as epoch:
            await plugin._docs_read(docs_input(host_epoch="old"), None)
        assert epoch.value.code == "stale_host_epoch"
        with pytest.raises(ServiceError, match="справка вне UI scope: other:doc"):
            await plugin._docs_read(docs_input(doc_id="other:doc"), None)
        with pytest.raises(ServiceError, match="неизвестные поля input"):
            await plugin._docs_read(docs_input(extra=1), None)
        with pytest.raises(ServiceError, match="непустой строкой"):
            await plugin._docs_read(docs_input(section_id=""), None)
    finally:
        await plugin.close()


async def test_unknown_instance_in_open(tmp_path) -> None:
    plugin, env = build(tmp_path, foreign=False)
    from serafima_ui_catalog.plugin import UiCatalogPlugin

    broken = UiCatalogPlugin(("missing",), env)
    with pytest.raises(ConfigError, match="экземпляр не найден: missing"):
        await broken._read({}, None)


async def test_settings_schema_returns_flat_json_schema(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=True)
    await plugin.open()
    try:
        schema = await plugin._settings_schema({}, None)
        assert schema["schema_version"] == 1
        assert schema["host_epoch"] == "epoch-test"
        assert schema["catalog_revision"] == "rev-test"
        sources = schema["sources"]
        assert isinstance(sources, list) and sources
        assert all(
            {"instance_id", "queries", "commands", "cabinet_views", "settings"}
            <= set(row)
            for row in sources
        )
    finally:
        await plugin.close()
