from __future__ import annotations

import copy
import hashlib
from importlib.resources import files
from pathlib import Path
from typing import Any

from serafima_plugin_api import (
    CallContext,
    JsonObject,
    PackageIdentity,
    ServiceError,
)
from serafima_plugin_api.composition import CompositionSnapshot

from serafima_ui_catalog.plugin import UiCatalogPlugin

CONTEXT = "example.formatter.context.v0"


def ui_catalog_resource() -> JsonObject:

    digest = hashlib.sha256(
        files("serafima_ui_catalog")
        .joinpath("resources/docs/usage/basics.md")
        .read_bytes()
    ).hexdigest()
    return {
        "package": "serafima_ui_catalog",
        "path": "resources/docs/usage/basics.md",
        "media_type": "text/markdown",
        "sha256": digest,
    }


def docs_entry() -> JsonObject:
    resource = ui_catalog_resource()
    return {
        "local_id": "usage",
        "kind": "self.docs",
        "contract_version": "v0",
        "payload": {
            "doc_id": "usage",
            "doc_revision": 1,
            "locale": "ru",
            "title": "Справка formatter",
            "summary": "Регистр текста и история настроек",
            "tags": [],
            "sections": [
                {
                    "section_id": "case",
                    "title": "Регистр",
                    "order": 1,
                    "resource": resource,
                }
            ],
            "setting_refs": [],
            "command_refs": [],
            "ui_targets": [],
        },
        "resources": [resource],
        "service_contracts": [],
        "services": {},
    }


def formatter_instance() -> JsonObject:
    return {
        "instance_id": "formatter",
        "plugin_id": "example.text.formatter",
        "factory": "tests:formatter",
        "artifact": {
            "distribution": "serafima-ui-catalog",
            "version": "0.1.0",
            "root_package": "serafima_ui_catalog",
            "source_kind": "editable",
            "code_sha256": "1" * 64,
            "wheel_sha256": None,
        },
        "provides": ["example.formatter.settings.history.v0"],
        "requires": {},
        "bindings": {},
        "contributions": [
            {
                "local_id": "set_case",
                "kind": "command",
                "contract_version": "v0",
                "payload": {
                    "title": "Изменить регистр",
                    "requires_resource_revision": True,
                    "replay": "same_request_id",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "case": {
                                "type": "string",
                                "enum": ["preserve", "upper", "lower"],
                            }
                        },
                        "required": ["case"],
                        "additionalProperties": False,
                    },
                    "handler": {"contract": "example.formatter.settings.set_case.v0"},
                    "request_query": {
                        "id": "request",
                        "service": {"contract": "example.formatter.requests.read.v0"},
                        "input_schema": {
                            "type": "object",
                            "properties": {
                                "request_id": {"type": "string", "minLength": 1}
                            },
                            "required": ["request_id"],
                            "additionalProperties": False,
                        },
                    },
                },
                "resources": [],
                "service_contracts": [
                    "example.formatter.settings.set_case.v0",
                    "example.formatter.requests.read.v0",
                ],
                "services": {
                    contract: {
                        "instance_id": "formatter",
                        "contract": contract,
                        "host_epoch": "epoch-test",
                        "catalog_revision": "rev-test",
                    }
                    for contract in (
                        "example.formatter.settings.set_case.v0",
                        "example.formatter.requests.read.v0",
                    )
                },
            },
            {
                "local_id": "tasks",
                "kind": "ui.surface",
                "contract_version": "v1",
                "payload": {
                    "title": "Задачи",
                    "context_contract": CONTEXT,
                    "presentation": "route",
                    "content": {
                        "type": "component",
                        "module_id": "tasks_view",
                        "export_id": "TasksView",
                        "props_contract": CONTEXT,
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
            },
            {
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
                "service_contracts": ["example.formatter.settings.history.v0"],
                "services": {
                    "example.formatter.settings.history.v0": {
                        "instance_id": "formatter",
                        "contract": "example.formatter.settings.history.v0",
                        "host_epoch": "epoch-test",
                        "catalog_revision": "rev-test",
                    }
                },
            },
            docs_entry(),
        ],
    }


class TestEnv:
    def __init__(self, state_dir: Path, instances: list[JsonObject]) -> None:
        self.instance_id = "catalog-test"
        self.state_dir = state_dir
        self.artifact = PackageIdentity(
            distribution="serafima-ui-catalog",
            version="0.1.0",
            root_package="serafima_ui_catalog",
            source_kind="editable",
            code_sha256="0" * 64,
            wheel_sha256=None,
        )
        self._instances = instances

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        raise ServiceError("not_found", "call не поддерживается в тестах", {})

    async def call_ref(
        self, ref: Any, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        raise ServiceError("not_found", "call_ref не поддерживается в тестах", {})

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        return None

    def spawn(self, coroutine: Any) -> Any:
        raise NotImplementedError

    def composition(self) -> Any:
        return CompositionSnapshot("epoch-test", "rev-test", self._instances)


def build(tmp_path: Path, *, foreign: bool = True) -> tuple[UiCatalogPlugin, TestEnv]:
    from serafima_ui_catalog.plugin import create

    instances = [formatter_instance()]
    if foreign:
        second = copy.deepcopy(instances[0])
        second["instance_id"] = "formatter_2"
        for entry in second["contributions"]:
            entry["services"] = {
                contract: {**service, "instance_id": "formatter_2"}
                for contract, service in entry["services"].items()
            }
        instances.append(second)
    env = TestEnv(tmp_path / "state", instances)
    plugin = create({"instance_ids": ["formatter"]}, env)
    return plugin, env
