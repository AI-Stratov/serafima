from __future__ import annotations

import json
import os
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import load_ui_package


class ExternalPlugin:
    api_version = "0.1"
    plugin_id = "test.external.consumer"
    requires: dict[str, str] = {}

    def __init__(self, env: PluginEnv) -> None:
        self._path = env.state_dir / "settings.json"
        self.contributions = load_ui_package(
            "serafima_external_consumer",
            "resources/contributions.toml",
            owner=env.artifact,
        )
        self.provides = {
            "external.settings.read.v0": self.read,
            "external.settings.write.v0": self.write,
            "external.settings.request.v0": self.request,
            "external.settings.history.v0": self.history,
            "external.fixture.error.v0": self.error,
        }

    async def open(self) -> None:
        if not self._path.exists():
            self._save({"value": "first", "revision": "s1", "receipts": {}})

    async def close(self) -> None:
        pass

    def _read(self) -> dict:
        return json.loads(self._path.read_text())

    def _save(self, value: dict) -> None:
        temporary = self._path.with_suffix(".next")
        temporary.write_text(json.dumps(value, ensure_ascii=False))
        os.replace(temporary, self._path)

    async def read(self, payload: JsonObject, context: CallContext) -> JsonObject:
        if payload != {}:
            raise ServiceError("bad_request", "Ожидается пустой объект", {})
        value = self._read()
        return {"value": value["value"], "resource_revision": value["revision"]}

    async def write(self, payload: JsonObject, context: CallContext) -> JsonObject:
        if set(payload) != {"value", "request_id", "expected_resource_revision"}:
            raise ServiceError("bad_request", "Некорректные поля настройки", {})
        if payload["value"] not in ("first", "second", "third"):
            raise ServiceError("bad_request", "Неизвестное значение настройки", {})
        state = self._read()
        saved = state["receipts"].get(payload["request_id"])
        if saved is not None:
            if (
                saved["input"] != {"value": payload["value"]}
                or saved["before_revision"] != payload["expected_resource_revision"]
            ):
                raise ServiceError(
                    "request_id_conflict", "Идентификатор запроса уже использован", {}
                )
            return saved
        if payload["expected_resource_revision"] != state["revision"]:
            raise ServiceError("stale_revision", "Настройка уже изменилась", {})
        changed = payload["value"] != state["value"]
        revision = (
            f"s{int(state['revision'][1:]) + 1}" if changed else state["revision"]
        )
        receipt = {
            "request_id": payload["request_id"],
            "command_id": "set_value",
            "input": {"value": payload["value"]},
            "before_revision": state["revision"],
            "resource_revision": revision,
            "changed": changed,
            "result": {"value": payload["value"]},
        }
        state.update(value=payload["value"], revision=revision)
        state["receipts"][payload["request_id"]] = receipt
        self._save(state)
        return receipt

    async def request(self, payload: JsonObject, context: CallContext) -> JsonObject:
        receipt = self._read()["receipts"].get(payload.get("request_id"))
        if receipt:
            return {"status": "done", "receipt": receipt}
        return {"status": "not_recorded"}

    async def history(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return {"changes": list(self._read()["receipts"].values())}

    async def error(self, payload: JsonObject, context: CallContext) -> JsonObject:
        raise ServiceError("fixture_error", "Контрольная ошибка внешнего плагина", {})


def create(config: JsonObject, env: PluginEnv) -> ExternalPlugin:
    if config != {}:
        raise ConfigError("Настройки экземпляра должны быть пустыми")
    return ExternalPlugin(env)


def create_incompatible(config: JsonObject, env: PluginEnv) -> ExternalPlugin:
    plugin = create(config, env)
    plugin.api_version = "99"
    return plugin


class ExternalModel:
    api_version = "0.1"
    plugin_id = "test.external.model"
    requires: dict[str, str] = {}
    contributions: tuple = ()

    def __init__(self) -> None:
        self.provides = {"model.complete.v0": self.complete}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def complete(self, payload: JsonObject, context: CallContext) -> JsonObject:
        raise ServiceError(
            "fixture_only", "В проверке кабинета модель не вызывается", {}
        )


def create_model(config: JsonObject, env: PluginEnv) -> ExternalModel:
    if config != {}:
        raise ConfigError("Настройки модели должны быть пустыми")
    return ExternalModel()
