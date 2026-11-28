from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

DISTRIBUTION = "serafima-cli-example"
PACKAGE = "serafima_cli_example"
PLUGIN_ID = "example.cli.ping"
CONTRACT = f"{PLUGIN_ID}.v0"
FACTORY = f"{PACKAGE}.plugin:create"

MANIFEST = """\
manifest_version = 1

[[contributions]]
local_id = "usage"
kind = "self.docs"
contract_version = "v0"

[contributions.payload]
doc_id = "usage"
doc_revision = 1
locale = "ru"
title = "Сервис пинга"
summary = "Отвечает на пинг"
tags = ["пример"]
setting_refs = []
command_refs = []
ui_targets = []

[[contributions.payload.sections]]
section_id = "basics"
title = "Как работает"
order = 1

[contributions.payload.sections.resource]
package = "serafima_cli_example"
path = "resources/docs/usage/basics.md"
media_type = "text/markdown"
"""

PLUGIN_PY = f"""\

from serafima_plugin_api import JsonObject, PluginEnv
from serafima_plugin_sdk import load_contributions

CONTRACT = "{CONTRACT}"
PACKAGE = "{PACKAGE}"
MANIFEST = "resources/contributions.toml"


def create(config: JsonObject, env: PluginEnv):
    return PingPlugin(env)


class PingPlugin:
    api_version = "0.1"
    plugin_id = "{PLUGIN_ID}"
    requires: dict[str, str] = {{}}

    def __init__(self, env: PluginEnv) -> None:
        self.provides = {{CONTRACT: _ping}}
        self.contributions = load_contributions(
            PACKAGE, MANIFEST, owner=env.artifact
        )

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass


async def _ping(payload, context):
    return {{"reply": "pong"}}
"""

PROJECT_TOML = """\
[project]
name = "serafima-cli-example"
version = "0.1.0"
description = "Тестовый CLI-плагин"
requires-python = ">=3.13,<3.14"

[tool.serafima.plugin]
factory = "serafima_cli_example.plugin:create"
package = "serafima_cli_example"
manifest = "resources/contributions.toml"

[build-system]
requires = ["poetry-core==2.2.1"]
build-backend = "poetry.core.masonry.api"
"""

TEMPLATE = Path(__file__).resolve().parents[3].parent / "plugin-template"


def write_project(root: Path, *, block: bool = True) -> Path:
    package = root / "src" / PACKAGE
    (package / "resources" / "docs" / "usage").mkdir(parents=True)
    (package / "resources" / "contributions.toml").write_text(
        MANIFEST, encoding="utf-8"
    )
    (package / "resources" / "docs" / "usage" / "basics.md").write_text(
        "# Пинг\n\nОтвет на пинг.\n", encoding="utf-8"
    )
    (package / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    (package / "plugin.py").write_text(PLUGIN_PY, encoding="utf-8")
    toml = PROJECT_TOML if block else PROJECT_TOML.split("[tool.serafima")[0]
    (root / "pyproject.toml").write_text(toml, encoding="utf-8")
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_ok.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    return root


def run_cli(
    env: dict[str, str], *args: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "serafima_plugin_sdk.cli", *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def with_pythonpath(target: Path) -> dict[str, str]:
    env = dict(os.environ)
    extra = os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    env["PYTHONPATH"] = f"{target}{extra}"
    return env


def build_and_install(project: Path, target: Path) -> None:
    out = target.parent / f"{target.name}-wheel"
    out.mkdir()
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
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--target",
            str(target),
            "--no-deps",
            "--disable-pip-version-check",
            "--quiet",
            *(str(wheel) for wheel in out.glob("*.whl")),
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="session")
def mini(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    project = write_project(tmp_path_factory.mktemp("cli-mini"))
    target = tmp_path_factory.mktemp("cli-target") / "installed"
    build_and_install(project, target)
    return SimpleNamespace(project=project, target=target, env=with_pythonpath(target))


def test_check_project_passes(mini: SimpleNamespace) -> None:
    completed = run_cli(mini.env, "check", str(mini.project))
    assert completed.returncode == 0, completed
    assert DISTRIBUTION in completed.stdout
    assert "installed" in completed.stdout


def test_check_installed_passes(mini: SimpleNamespace) -> None:
    completed = run_cli(
        mini.env,
        "check",
        "--installed",
        FACTORY,
        "--distribution",
        DISTRIBUTION,
    )
    assert completed.returncode == 0, completed


def test_check_project_without_block(
    mini: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> None:
    project = write_project(tmp_path_factory.mktemp("cli-noblock"), block=False)
    completed = run_cli(mini.env, "check", str(project))
    assert completed.returncode == 1, completed
    assert "[tool.serafima.plugin]" in completed.stderr


def test_check_reports_missing_installation(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    root = tmp_path_factory.mktemp("cli-absent")
    project = write_project(root)
    toml = PROJECT_TOML.replace(f'name = "{DISTRIBUTION}"', 'name = "serafima-absent"')
    (project / "pyproject.toml").write_text(toml, encoding="utf-8")
    completed = run_cli(dict(os.environ), "check", str(project))
    assert completed.returncode == 1, completed
    assert "не установлена" in completed.stderr


def test_check_broken_declaration(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    root = tmp_path_factory.mktemp("cli-broken")
    project = write_project(root)
    (project / "src" / PACKAGE / "resources" / "docs" / "usage" / "basics.md").unlink()
    target = root / "installed"
    build_and_install(project, target)
    completed = run_cli(with_pythonpath(target), "check", str(project))
    assert completed.returncode == 1, completed
    assert "ресурс не найден" in completed.stderr


def test_check_does_not_modify_sys_path(
    mini: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(mini.target))
    from serafima_plugin_sdk.check import check_project

    before = list(sys.path)
    try:
        check_project(mini.project)
    finally:
        sys.modules.pop(PACKAGE, None)
        sys.modules.pop(f"{PACKAGE}.plugin", None)
    assert list(sys.path) == before


def test_test_command_passes(mini: SimpleNamespace) -> None:
    completed = run_cli(dict(os.environ), "test", str(mini.project))
    assert completed.returncode == 0, completed


def test_test_command_fails(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    project = write_project(tmp_path_factory.mktemp("cli-failtests"))
    (project / "tests" / "test_bad.py").write_text(
        "def test_bad():\n    assert False\n", encoding="utf-8"
    )
    completed = run_cli(dict(os.environ), "test", str(project))
    assert completed.returncode == 1, completed


def test_build_checks_wheel(
    mini: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    poetry = os.environ.get("POETRY", "")
    if not poetry:
        pytest.skip("путь к Poetry не задан в POETRY")
    completed = run_cli(mini.env, "build", str(mini.project), "--poetry", poetry)
    assert completed.returncode == 0, completed
    wheels = list((mini.project / "dist").glob(f"{PACKAGE}-0.1.0-*.whl"))
    assert wheels, completed
    with zipfile.ZipFile(wheels[0]) as archive:
        metadata = archive.read(f"{PACKAGE}-0.1.0.dist-info/METADATA")
        assert b"Name: serafima-cli-example" in metadata
        assert b"Version: 0.1.0" in metadata


def test_build_rejects_missing_poetry(mini: SimpleNamespace) -> None:
    completed = run_cli(
        mini.env, "build", str(mini.project), "--poetry", "/nonexistent/poetry"
    )
    assert completed.returncode == 1, completed
    assert "не найден" in completed.stderr


@pytest.fixture(scope="session")
def generated(
    mini: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    if not TEMPLATE.is_dir():
        pytest.skip("plugin-template не найден рядом с sdk")
    out = tmp_path_factory.mktemp("cli-init")
    completed = run_cli(
        mini.env,
        "init",
        "my-test-plugin",
        "--package",
        "my_test_plugin",
        "--plugin-id",
        "example.test.ping",
        "--title",
        "Тестовый плагин",
        "--template",
        "service",
        "--source",
        str(TEMPLATE),
        "--output-dir",
        str(out),
    )
    target = out / "my-test-plugin"
    installed = tmp_path_factory.mktemp("cli-init-target") / "installed"
    build_and_install(target, installed)
    return SimpleNamespace(
        result=completed,
        project=target,
        installed=installed,
        env=with_pythonpath(installed),
    )


def test_init_generates_service_project(generated: SimpleNamespace) -> None:
    assert generated.result.returncode == 0, generated.result
    assert "check пропущен" in generated.result.stderr
    assert "не установлена" in generated.result.stderr
    assert (generated.project / "pyproject.toml").is_file()
    assert (generated.project / "src" / "my_test_plugin" / "plugin.py").is_file()
    assert (generated.project / ".serafima-template.json").is_file()
    assert (generated.project / ".pre-commit-config.yaml").is_file()
    metadata = tomllib.loads((generated.project / "pyproject.toml").read_text())
    assert metadata["project"]["authors"] == [
        {"name": "Serafima maintainers", "email": "maintainers@example.invalid"}
    ]
    metadata_file = generated.installed / "my_test_plugin-0.1.0.dist-info" / "METADATA"
    assert "Author: Serafima maintainers\n" in metadata_file.read_text()
    assert "Author-email: maintainers@example.invalid\n" in metadata_file.read_text()
    assert (
        json.loads((generated.project / ".serafima-template.json").read_text())[
            "template_version"
        ]
        == json.loads((TEMPLATE / ".serafima-template.json").read_text())[
            "template_version"
        ]
    )
    assert (
        generated.project
        / "src"
        / "my_test_plugin"
        / "resources"
        / "docs"
        / "usage"
        / "basics.md"
    ).is_file()


def test_init_rejects_occupied_directory(generated: SimpleNamespace) -> None:
    completed = run_cli(
        generated.env,
        "init",
        "my-test-plugin",
        "--package",
        "my_test_plugin",
        "--plugin-id",
        "example.test.ping",
        "--title",
        "Тестовый плагин",
        "--source",
        str(TEMPLATE),
        "--output-dir",
        str(generated.project.parent),
    )
    assert completed.returncode == 1, completed
    assert "уже существует" in completed.stderr


@pytest.mark.parametrize(
    ("name", "package", "plugin_id"),
    [
        ("Bad_Name", "my_test_plugin", "example.test.ping"),
        ("ok-name", "1bad", "example.test.ping"),
        ("ok-name", "my_test_plugin", "Example.X"),
    ],
)
def test_init_rejects_bad_arguments(
    generated: SimpleNamespace,
    tmp_path_factory: pytest.TempPathFactory,
    name: str,
    package: str,
    plugin_id: str,
) -> None:
    completed = run_cli(
        generated.env,
        "init",
        name,
        "--package",
        package,
        "--plugin-id",
        plugin_id,
        "--title",
        "Тестовый плагин",
        "--source",
        str(TEMPLATE),
        "--output-dir",
        str(tmp_path_factory.mktemp("cli-init-bad")),
    )
    assert completed.returncode == 1, completed


def test_init_generated_project_passes_check(generated: SimpleNamespace) -> None:
    completed = run_cli(generated.env, "check", str(generated.project))
    assert completed.returncode == 0, completed


def test_init_generated_project_passes_check_installed(
    generated: SimpleNamespace,
) -> None:
    completed = run_cli(
        generated.env,
        "check",
        "--installed",
        "my_test_plugin.plugin:create",
        "--distribution",
        "my-test-plugin",
    )
    assert completed.returncode == 0, completed


def test_init_generated_project_tests_pass(generated: SimpleNamespace) -> None:
    completed = run_cli(generated.env, "test", str(generated.project))
    assert completed.returncode == 0, completed


def test_generated_plugin_roundtrip_through_harness(
    generated: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from serafima_plugin_api import identify_package
    from serafima_plugin_sdk import PluginHarness

    monkeypatch.syspath_prepend(str(generated.installed))
    artifact = identify_package("my-test-plugin", "my_test_plugin")
    try:
        module = importlib.import_module("my_test_plugin.plugin")

        async def scenario() -> None:
            async with PluginHarness(
                module.create, {}, "instance", tmp_path / "state", artifact
            ) as harness:
                result = await harness.invoke(
                    "example.test.ping.v0", {"text": " привет "}
                )
                assert result == {"text": "привет"}
                doc = await harness.docs_read("usage", "basics")
                assert doc["doc_id"] == "example.test.ping:usage"

        asyncio.run(scenario())
    finally:
        sys.modules.pop("my_test_plugin", None)
        sys.modules.pop("my_test_plugin.plugin", None)
        sys.modules.pop("my_test_plugin.services", None)


@pytest.fixture(scope="session")
def generated_ui(
    mini: SimpleNamespace, tmp_path_factory: pytest.TempPathFactory
) -> SimpleNamespace:
    if not TEMPLATE.is_dir():
        pytest.skip("plugin-template не найден рядом с sdk")
    out = tmp_path_factory.mktemp("cli-init-ui")
    completed = run_cli(
        mini.env,
        "init",
        "my-ui-plugin",
        "--package",
        "my_ui_plugin",
        "--plugin-id",
        "example.test.ui",
        "--title",
        "Тестовый UI плагин",
        "--template",
        "managed-ui",
        "--source",
        str(TEMPLATE),
        "--output-dir",
        str(out),
    )
    target = out / "my-ui-plugin"
    installed = tmp_path_factory.mktemp("cli-init-ui-target") / "installed"
    build_and_install(target, installed)
    return SimpleNamespace(
        result=completed,
        project=target,
        installed=installed,
        env=with_pythonpath(installed),
    )


def test_init_generates_managed_ui_project(generated_ui: SimpleNamespace) -> None:
    assert generated_ui.result.returncode == 0, generated_ui.result
    manifest = (
        generated_ui.project
        / "src"
        / "my_ui_plugin"
        / "resources"
        / "contributions.toml"
    )
    assert manifest.read_text(encoding="utf-8").startswith("manifest_version = 2")
    assert (generated_ui.project / "frontend" / "package.json").is_file()
    assert (generated_ui.project / "frontend" / "index.ts").is_file()
    profile = json.loads(
        (generated_ui.project / "examples/client-profile.json").read_text()
    )
    assert profile["windows"][0]["root_surface"] == {
        "owner": {"source": "client", "instance_id": "workspace_a"},
        "kind": "surface",
        "local_id": "workspace",
    }


def test_managed_ui_placement_uses_optional_cabinet_slot(
    generated_ui: SimpleNamespace,
) -> None:
    manifest = tomllib.loads(
        (
            generated_ui.project / "src/my_ui_plugin/resources/contributions.toml"
        ).read_text()
    )
    placement = next(
        item for item in manifest["contributions"] if item["kind"] == "ui.placement"
    )["payload"]
    assert placement["target"] == {
        "role": "cabinet_extensions",
        "slot_id": "extensions",
        "contract": "cabinet.extensions.v1",
        "context_contract": "ui.empty.v1",
    }
    assert placement["content"]["props_contract"] == "ui.empty.v1"


def test_init_service_project_has_no_frontend(generated: SimpleNamespace) -> None:
    assert not (generated.project / "frontend").exists()


def test_init_managed_ui_project_passes_check(generated_ui: SimpleNamespace) -> None:
    completed = run_cli(generated_ui.env, "check", str(generated_ui.project))
    assert completed.returncode == 0, completed


def test_init_managed_ui_project_tests_pass(generated_ui: SimpleNamespace) -> None:
    completed = run_cli(generated_ui.env, "test", str(generated_ui.project))
    assert completed.returncode == 0, completed


def test_generated_managed_ui_roundtrip_through_harness(
    generated_ui: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from serafima_plugin_api import identify_package
    from serafima_plugin_sdk import PluginHarness, compile_ui_catalog

    monkeypatch.syspath_prepend(str(generated_ui.installed))
    artifact = identify_package("my-ui-plugin", "my_ui_plugin")
    try:
        module = importlib.import_module("my_ui_plugin.plugin")

        async def scenario() -> None:
            async with PluginHarness(
                module.create, {}, "instance", tmp_path / "state", artifact
            ) as harness:
                result = await harness.invoke("example.test.ui.progress.v0", {})
                assert result["example_data"] is True
                rows = result["rows"]
                assert isinstance(rows, list) and rows
                first = rows[0]
                assert isinstance(first, dict) and first["id"] == "read"
                catalog = compile_ui_catalog(harness.snapshot(), ["instance"])
                assert catalog.instance_ids == ("instance",)

        asyncio.run(scenario())
    finally:
        sys.modules.pop("my_ui_plugin", None)
        sys.modules.pop("my_ui_plugin.plugin", None)
        sys.modules.pop("my_ui_plugin.services", None)
