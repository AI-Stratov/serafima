import json
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from serafima_plugin_api import PackageIdentity, identify_package

DISTRIBUTION = "serafima-example-formatter"
ROOT_PACKAGE = "serafima_example_formatter"
MANIFEST_PATH = "resources/contributions.toml"
DOC_PATH = "resources/docs/usage/basics.md"

PROVIDES = frozenset(
    {
        "example.formatter.format.v0",
        "example.formatter.settings.read.v0",
        "example.formatter.settings.set_case.v0",
        "example.formatter.settings.history.v0",
        "example.formatter.requests.read.v0",
    }
)

CONTRIBUTIONS_TOML = """\
manifest_version = 1

[[contributions]]
local_id = "case"
kind = "settings.schema"
contract_version = "v0"

[contributions.payload]
key = "case"
title = "Регистр"
scope = "server"
default = "preserve"

[contributions.payload.schema]
type = "string"
enum = ["preserve", "upper", "lower"]

[contributions.payload.read]
contract = "example.formatter.settings.read.v0"

[contributions.payload.update]
contract = "example.formatter.settings.set_case.v0"

[contributions.payload.history]
contract = "example.formatter.settings.history.v0"

[contributions.payload.history_query]
id = "history"

[contributions.payload.history_query.service]
contract = "example.formatter.settings.history.v0"

[contributions.payload.history_query.input_schema]
type = "object"
required = ["limit"]
additionalProperties = false

[contributions.payload.history_query.input_schema.properties]

[contributions.payload.history_query.input_schema.properties.limit]
type = "integer"
minimum = 1
maximum = 100

[contributions.payload.docs_ref]
kind = "self.docs"
local_id = "usage"
section_id = "case"

[[contributions]]
local_id = "set_case"
kind = "command"
contract_version = "v0"

[contributions.payload]
title = "Изменить регистр"
requires_resource_revision = true
replay = "same_request_id"

[contributions.payload.input_schema]
type = "object"
required = ["case"]
additionalProperties = false

[contributions.payload.input_schema.properties]

[contributions.payload.input_schema.properties.case]
type = "string"
enum = ["preserve", "upper", "lower"]

[contributions.payload.handler]
contract = "example.formatter.settings.set_case.v0"

[contributions.payload.request_query]
id = "request"

[contributions.payload.request_query.service]
contract = "example.formatter.requests.read.v0"

[contributions.payload.request_query.input_schema]
type = "object"
required = ["request_id"]
additionalProperties = false

[contributions.payload.request_query.input_schema.properties]

[contributions.payload.request_query.input_schema.properties.request_id]
type = "string"
minLength = 1
maxLength = 128

[[contributions]]
local_id = "settings"
kind = "cabinet.view"
contract_version = "v0"

[contributions.payload]
title = "Формат текста"
group = "extensions"
order = 100
renderer = "form.v0"
revision_field = "resource_revision"

[contributions.payload.query]
id = "settings"

[contributions.payload.query.service]
contract = "example.formatter.settings.read.v0"

[contributions.payload.query.input_schema]
type = "object"
required = []
additionalProperties = false
properties = {}

[[contributions.payload.fields]]
id = "case"
label = "Регистр"
type = "select"

[contributions.payload.fields.setting_ref]
kind = "settings.schema"
local_id = "case"

[[contributions.payload.fields.options]]
value = "preserve"
label = "Сохранить"

[[contributions.payload.fields.options]]
value = "upper"
label = "Верхний"

[[contributions.payload.fields.options]]
value = "lower"
label = "Нижний"

[[contributions.payload.actions]]
id = "save"
title = "Сохранить"
input_fields = ["case"]

[contributions.payload.actions.command_ref]
kind = "command"
local_id = "set_case"

[[contributions]]
local_id = "usage"
kind = "self.docs"
contract_version = "v0"

[contributions.payload]
doc_id = "usage"
doc_revision = 1
locale = "ru"
title = "Формат текста"
summary = "Очистка краёв строки и выбор регистра"
tags = ["текст", "регистр"]
setting_refs = [{ kind = "settings.schema", local_id = "case" }]
command_refs = [{ kind = "command", local_id = "set_case" }]
ui_targets = [{ view_id = "settings", field_id = "case" }]

[[contributions.payload.sections]]
section_id = "case"
title = "Регистр"
order = 1

[contributions.payload.sections.resource]
package = "serafima_example_formatter"
path = "resources/docs/usage/basics.md"
media_type = "text/markdown"
"""

PROJECT_TOML = """\
[project]
name = "serafima-example-formatter"
version = "0.1.0"
description = "Тестовый плагин ресурсов"
requires-python = ">=3.13,<3.14"

[build-system]
requires = ["poetry-core==2.2.1"]
build-backend = "poetry.core.masonry.api"
"""


def _write_project(root: Path, manifest: str) -> Path:
    package = root / "src" / ROOT_PACKAGE
    (package / "resources" / "docs" / "usage").mkdir(parents=True)
    (package / "__init__.py").write_text(
        '__version__ = "0.1.0"\n', encoding="utf-8", newline="\n"
    )
    (package / "resources" / "contributions.toml").write_text(
        manifest, encoding="utf-8", newline="\n"
    )
    (package / "resources" / "docs" / "usage" / "basics.md").write_text(
        "# Формат текста\n\nСправка тестового плагина.\n",
        encoding="utf-8",
        newline="\n",
    )
    (root / "pyproject.toml").write_text(PROJECT_TOML, encoding="utf-8", newline="\n")
    return root


def _write_editable_metadata(root: Path) -> None:
    dist_info = root / "src" / f"{DISTRIBUTION.replace('-', '_')}-0.1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: serafima-example-formatter\nVersion: 0.1.0\n",
        encoding="utf-8",
        newline="\n",
    )
    (dist_info / "direct_url.json").write_text(
        json.dumps({"url": root.resolve().as_uri(), "dir_info": {"editable": True}}),
        encoding="utf-8",
        newline="\n",
    )
    (dist_info / "RECORD").write_text("", encoding="utf-8", newline="\n")


OwnerFactory = Callable[..., PackageIdentity]


@pytest.fixture
def editable_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[OwnerFactory]:
    def factory(manifest: str = CONTRIBUTIONS_TOML) -> PackageIdentity:
        project = _write_project(tmp_path / "editable", manifest)
        _write_editable_metadata(project)
        monkeypatch.syspath_prepend(str(project / "src"))
        return identify_package(DISTRIBUTION, ROOT_PACKAGE)

    yield factory
    sys.modules.pop(ROOT_PACKAGE, None)


@pytest.fixture(scope="session")
def unpacked_wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    project = tmp_path_factory.mktemp("wheel-src")
    out = tmp_path_factory.mktemp("wheel-out")
    _write_project(project, CONTRIBUTIONS_TOML)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            str(project),
            "--no-deps",
            "--disable-pip-version-check",
            "--quiet",
            "-w",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    (wheel_path,) = out.glob("*.whl")
    unpacked = out / "unpacked"
    with zipfile.ZipFile(wheel_path) as archive:
        archive.extractall(unpacked)
    return unpacked


@pytest.fixture
def installed_owner(
    unpacked_wheel: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PackageIdentity]:
    monkeypatch.syspath_prepend(str(unpacked_wheel))
    yield identify_package(DISTRIBUTION, ROOT_PACKAGE)
    sys.modules.pop(ROOT_PACKAGE, None)


PLUGIN_ID = "example.text.formatter"


def _formatter_factory(owner: PackageIdentity, state: dict, calls: list):
    from serafima_plugin_api import ServiceError
    from serafima_plugin_sdk import load_contributions

    class FormatterPlugin:
        api_version = "0.1"
        plugin_id = PLUGIN_ID
        requires: dict[str, str] = {}

        def __init__(self, config, env) -> None:
            self.config = config
            self.env = env
            self.provides = {
                "example.formatter.format.v0": self._format,
                "example.formatter.settings.read.v0": self._read,
                "example.formatter.settings.set_case.v0": self._set_case,
                "example.formatter.requests.read.v0": self._read_requests,
                "example.formatter.settings.history.v0": self._history,
            }
            self.contributions = load_contributions(
                ROOT_PACKAGE, MANIFEST_PATH, owner=owner
            )

        async def open(self) -> None:
            state["opened"] = True

        async def close(self) -> None:
            state["closed"] = True

        async def _format(self, payload, context):
            return {
                "text": payload["text"].strip(),
                "case": state["case"],
                "settings_revision": state["revision"],
            }

        async def _read(self, payload, context):
            return {"case": state["case"], "resource_revision": state["revision"]}

        async def _set_case(self, payload, context):
            calls.append(("set_case", dict(payload)))
            if payload["expected_resource_revision"] != state["revision"]:
                raise ServiceError(
                    "stale_revision",
                    "настройка изменилась",
                    {"current_resource_revision": state["revision"]},
                )
            state["case"] = payload["case"]
            state["revision"] = f"s{int(state['revision'][1:]) + 1}"
            receipt = {
                "request_id": payload["request_id"],
                "case": payload["case"],
                "resource_revision": state["revision"],
            }
            state["receipts"][payload["request_id"]] = receipt
            return receipt

        async def _read_requests(self, payload, context):
            receipt = state["receipts"].get(payload["request_id"])
            if receipt is None:
                return {"status": "not_recorded"}
            return {"status": "done", "receipt": receipt}

        async def _history(self, payload, context):
            return {"changes": []}

    def factory(config, env):
        return FormatterPlugin(config, env)

    return factory


@pytest.fixture
def formatter_factory(editable_owner):
    owner = editable_owner()
    state = {
        "case": "preserve",
        "revision": "s1",
        "receipts": {},
        "opened": False,
        "closed": False,
    }
    calls: list[tuple[str, dict]] = []
    factory = _formatter_factory(owner, state, calls)
    factory.owner = owner
    factory.state = state
    factory.calls = calls
    return factory


def _dependent_factory():
    class DependentPlugin:
        api_version = "0.1"
        plugin_id = "example.text.strip"
        requires = {"model": "example.model.complete.v0"}
        contributions = ()

        def __init__(self, config, env) -> None:
            self.env = env
            self.provides = {"example.strip.v0": self._strip}

        async def open(self) -> None:
            pass

        async def close(self) -> None:
            pass

        async def _strip(self, payload, context):
            answer = await self.env.call("model", {"text": payload["text"]}, context)
            return {"text": answer["text"].strip()}

    return lambda config, env: DependentPlugin(config, env)


@pytest.fixture
def dependent_factory():
    return _dependent_factory()


def query_envelope(harness, **overrides):
    snapshot = harness.snapshot()
    envelope = {
        "request_id": "r1",
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_id": "formatter",
        "query_id": "settings",
        "input": {},
    }
    envelope.update(overrides)
    return envelope


def command_envelope(harness, **overrides):
    snapshot = harness.snapshot()
    envelope = {
        "request_id": "r1",
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_id": "formatter",
        "command_id": "set_case",
        "input": {"case": "upper"},
        "expected_resource_revision": "s1",
    }
    envelope.update(overrides)
    return envelope
