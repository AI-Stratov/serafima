from __future__ import annotations

from collections.abc import Callable

from serafima_plugin_api import ConfigError, Contribution, PackageIdentity

from .contracts.ui import (
    UI_CONTRACT_VERSION,
    UI_PLACEMENT_KIND,
    UI_QUERY_KIND,
    UI_SURFACE_KIND,
    parse_ui_placement,
    parse_ui_query,
    parse_ui_surface,
)
from .manifest import (
    ManifestContribution,
    _K_PARSERS,
    _load_entries,
    _parse_manifest_data,
    _read_manifest,
)

_UI_PARSERS: dict[str, tuple[Callable[[str, object], ManifestContribution], str]] = {
    UI_SURFACE_KIND: (parse_ui_surface, UI_CONTRACT_VERSION),
    UI_PLACEMENT_KIND: (parse_ui_placement, UI_CONTRACT_VERSION),
    UI_QUERY_KIND: (parse_ui_query, UI_CONTRACT_VERSION),
}

_PARSERS: dict[str, tuple[Callable[[str, object], ManifestContribution], str]] = {
    **_K_PARSERS,
    **_UI_PARSERS,
}


def load_ui_package(
    package: str, path: str, *, owner: PackageIdentity
) -> tuple[Contribution, ...]:
    return _load_entries(package, path, owner=owner, version=2, parsers=_PARSERS)


def load_manifest(
    package: str, path: str, *, owner: PackageIdentity
) -> tuple[Contribution, ...]:
    data = _read_manifest(package, path, owner=owner)
    version = data["manifest_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigError(f"manifest_version должен быть числом: {version!r}")
    if version == 1:
        return _parse_manifest_data(data, owner=owner, version=1, parsers=_K_PARSERS)
    if version == 2:
        return _parse_manifest_data(data, owner=owner, version=2, parsers=_PARSERS)
    raise ConfigError(f"manifest_version должен быть 1 или 2: {version!r}")
