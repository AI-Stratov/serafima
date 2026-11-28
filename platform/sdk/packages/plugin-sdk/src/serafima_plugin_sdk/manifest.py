from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import replace
from importlib.resources import as_file, files
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, Contribution, PackageIdentity

from .contracts import CONTRACT_VERSION
from .contracts.cabinet import CabinetViewContribution, parse_view
from .contracts.commands import CommandContribution, parse_command
from .contracts.docs import SelfDocsContribution, parse_docs
from .contracts.settings import SettingsSchemaContribution, parse_settings
from .contracts.ui import (
    UiPlacementContribution,
    UiQueryContribution,
    UiSurfaceContribution,
)
from .resources import resolve_resource, validate_resource_path
from serafima_plugin_api.context import JsonObject

type ManifestContribution = (
    SettingsSchemaContribution
    | CommandContribution
    | CabinetViewContribution
    | SelfDocsContribution
    | UiSurfaceContribution
    | UiPlacementContribution
    | UiQueryContribution
)

type ManifestEntryParser = Callable[[str, object], ManifestContribution]

_MANIFEST_KEYS = {"manifest_version", "contributions"}
_CONTRIBUTION_KEYS = {"local_id", "kind", "contract_version", "payload"}

_K_PARSERS: dict[str, tuple[ManifestEntryParser, str]] = {
    "settings.schema": (parse_settings, CONTRACT_VERSION),
    "command": (parse_command, CONTRACT_VERSION),
    "cabinet.view": (parse_view, CONTRACT_VERSION),
    "self.docs": (parse_docs, CONTRACT_VERSION),
}


def load_contributions(
    package: str, path: str, *, owner: PackageIdentity
) -> tuple[Contribution, ...]:
    return _load_entries(package, path, owner=owner, version=1, parsers=_K_PARSERS)


def _load_entries(
    package: str,
    path: str,
    *,
    owner: PackageIdentity,
    version: int,
    parsers: dict[str, tuple[ManifestEntryParser, str]],
) -> tuple[Contribution, ...]:
    data = _read_manifest(package, path, owner=owner)
    return _parse_manifest_data(data, owner=owner, version=version, parsers=parsers)


def _parse_manifest_data(
    data: JsonObject,
    *,
    owner: PackageIdentity,
    version: int,
    parsers: dict[str, tuple[ManifestEntryParser, str]],
) -> tuple[Contribution, ...]:
    manifest_version = data["manifest_version"]
    if (
        isinstance(manifest_version, bool)
        or not isinstance(manifest_version, int)
        or manifest_version != version
    ):
        raise ConfigError(
            f"manifest_version должен быть {version}: {manifest_version!r}"
        )
    entries = data["contributions"]
    if not isinstance(entries, list):
        raise ConfigError("contributions должен быть массивом")
    parsed = [_parse_entry(entry, parsers) for entry in entries]
    return tuple(
        cast(
            Contribution,
            replace(
                item,
                resources=tuple(
                    resolve_resource(declaration, owner=owner)
                    for declaration in _resource_declarations(item)
                ),
            ),
        )
        for item in parsed
    )


def _read_manifest(package: str, path: str, *, owner: PackageIdentity) -> JsonObject:
    if package != owner.root_package:
        raise ConfigError(
            f"манифест запрошен для {package}, владелец - {owner.root_package}"
        )
    validate_resource_path(path)
    try:
        anchor = files(owner.root_package)
        with (
            as_file(anchor) as root_dir,
            as_file(anchor.joinpath(*path.split("/"))) as file_path,
        ):
            root_path = Path(root_dir).resolve()
            resolved = Path(file_path).resolve()
    except (ModuleNotFoundError, OSError) as exc:
        raise ConfigError(f"манифест не найден: {path}") from exc
    if not resolved.is_relative_to(root_path) or not resolved.is_file():
        raise ConfigError(f"манифест не найден: {path}")
    try:
        text = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"манифест не читается: {path}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"манифест не разбирается: {path}") from exc
    unknown = set(data) - _MANIFEST_KEYS
    if unknown:
        raise ConfigError(f"неизвестные ключи манифеста: {', '.join(sorted(unknown))}")
    missing = _MANIFEST_KEYS - set(data)
    if missing:
        raise ConfigError(f"отсутствуют ключи манифеста: {', '.join(sorted(missing))}")
    return cast(JsonObject, data)


def manifest_version(package: str, path: str, *, owner: PackageIdentity) -> int:
    version = _read_manifest(package, path, owner=owner)["manifest_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigError(f"manifest_version должен быть числом: {version!r}")
    return version


def _parse_entry(
    entry: object,
    parsers: dict[str, tuple[ManifestEntryParser, str]],
) -> ManifestContribution:
    if not isinstance(entry, dict):
        raise ConfigError("вклад должен быть таблицей [[contributions]]")
    unknown = set(entry) - _CONTRIBUTION_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля вклада: {', '.join(sorted(unknown))}")
    missing = _CONTRIBUTION_KEYS - set(entry)
    if missing:
        raise ConfigError(f"отсутствуют поля вклада: {', '.join(sorted(missing))}")
    local_id = entry["local_id"]
    if not isinstance(local_id, str) or not local_id:
        raise ConfigError("local_id должен быть непустой строкой")
    kind = entry["kind"]
    if not isinstance(kind, str) or kind not in parsers:
        raise ConfigError(f"неизвестный kind вклада: {kind!r}")
    parser, contract_version = parsers[kind]
    if entry["contract_version"] != contract_version:
        raise ConfigError(
            f"contract_version должен быть {contract_version}: {entry['contract_version']!r}"
        )
    return parser(local_id, entry["payload"])


def _resource_declarations(item: ManifestContribution) -> tuple[JsonObject, ...]:
    if isinstance(item, SelfDocsContribution):
        return item.declared_resources
    return ()
