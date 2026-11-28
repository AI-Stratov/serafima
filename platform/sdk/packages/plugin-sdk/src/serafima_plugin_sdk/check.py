from __future__ import annotations

import asyncio
import importlib
import shutil
import tempfile
import tomllib
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from serafima_plugin_api import (
    AvailabilitySnapshot,
    ConfigError,
    PackageIdentity,
    Plugin,
    identify_package,
)
from serafima_plugin_sdk import load_manifest, validate_local_graph

_BLOCK_KEYS = {"factory", "package", "manifest"}


@dataclass(frozen=True)
class PluginBlock:
    factory: str
    package: str
    manifest: str
    distribution: str
    version: str


def read_block(project: Path) -> PluginBlock:
    pyproject = project / "pyproject.toml"
    if not pyproject.is_file():
        raise ConfigError(f"pyproject.toml не найден: {project}")
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"pyproject.toml не читается: {exc}") from exc
    block = data.get("tool", {}).get("serafima", {}).get("plugin")
    if not isinstance(block, dict):
        raise ConfigError("в pyproject.toml нет секции [tool.serafima.plugin]")
    unknown = set(block) - _BLOCK_KEYS
    if unknown:
        raise ConfigError(
            f"неизвестные поля [tool.serafima.plugin]: {', '.join(sorted(map(str, unknown)))}"
        )
    missing = _BLOCK_KEYS - set(block)
    if missing:
        raise ConfigError(
            f"в [tool.serafima.plugin] нет полей: {', '.join(sorted(missing))}"
        )
    values = {key: block[key] for key in _BLOCK_KEYS}
    for key, value in values.items():
        if not isinstance(value, str) or not value:
            raise ConfigError(f"поле {key} должно быть непустой строкой")
    project_section = data.get("project", {})
    if not isinstance(project_section, dict):
        raise ConfigError("в pyproject.toml нет таблицы [project]")
    name = project_section.get("name")
    version = project_section.get("version")
    if not isinstance(name, str) or not name:
        raise ConfigError("в [project] нет непустого name")
    if not isinstance(version, str) or not version:
        raise ConfigError("в [project] нет непустого version")
    return PluginBlock(distribution=name, version=version, **values)


def check_project(project: Path) -> PackageIdentity:
    block = read_block(project)
    identity = identify_package(block.distribution, block.package)
    load_manifest(block.package, block.manifest, owner=identity)
    _check_factory(block.factory, identity)
    return identity


def check_installed(factory: str, distribution: str) -> PackageIdentity:
    module = _factory_parts(factory)[0]
    identity = identify_package(distribution, module.split(".")[0])
    _check_factory(factory, identity)
    return identity


def _check_factory(factory: str, identity: PackageIdentity) -> None:
    plugin = _load_plugin(factory, identity)
    for contribution in plugin.contributions:
        contribution.validate()
    validate_local_graph(plugin.contributions, provides=plugin.provides)


def _load_plugin(factory: str, identity: PackageIdentity) -> Plugin:
    module_name, attribute = _factory_parts(factory)
    try:
        module = importlib.import_module(module_name)
        factory_fn = getattr(module, attribute)
    except (ImportError, AttributeError) as exc:
        raise ConfigError(
            f"factory не импортируется из установленного пакета: {factory}"
        ) from exc
    if not callable(factory_fn):
        raise ConfigError(f"factory не функция: {factory}")
    state_dir = Path(tempfile.mkdtemp(prefix="serafima-plugin-check-"))
    try:
        return factory_fn({}, _CheckEnv(identity, state_dir))
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(f"factory не создала плагин: {exc}") from exc
    finally:
        shutil.rmtree(state_dir, ignore_errors=True)


def _factory_parts(factory: str) -> tuple[str, str]:
    module_name, separator, attribute = factory.partition(":")
    if not separator or not module_name or not attribute:
        raise ConfigError(f"factory должен быть module:attr: {factory!r}")
    return module_name, attribute


class _CheckEnv:

    def __init__(self, artifact: PackageIdentity, state_dir: Path) -> None:
        self.instance_id = "check"
        self.state_dir = state_dir
        self.artifact = artifact

    async def call(self, alias: str, payload: object, context: object = None) -> object:
        raise ConfigError("check не исполняет вызовы сервисов")

    async def call_ref(
        self, ref: object, payload: object, context: object = None
    ) -> object:
        raise ConfigError("check не исполняет вызовы сервисов")

    async def emit(self, kind: str, payload: object, context: object = None) -> None:
        raise ConfigError("check не пишет технический trace")

    def spawn(self, coroutine: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        coroutine.close()
        raise ConfigError("check не запускает фоновые задачи")

    def composition(self) -> object:
        raise ConfigError("check не строит snapshot состава")

    def availability(self) -> AvailabilitySnapshot:
        raise ConfigError("check не запускает runtime")
