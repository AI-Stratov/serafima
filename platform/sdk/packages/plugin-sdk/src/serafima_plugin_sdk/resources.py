from __future__ import annotations

import hashlib
from pathlib import PurePosixPath

from serafima_plugin_api import ConfigError, PackageIdentity, ResourceRef
from serafima_plugin_api.artifacts import _read_verified_resource_bytes

_DECLARATION_KEYS = {"package", "path", "media_type"}


def validate_resource_path(path: object) -> str:
    if not isinstance(path, str) or not path:
        raise ConfigError("путь ресурса должен быть непустой строкой")
    parts = path.split("/")
    if PurePosixPath(path).is_absolute() or any(
        part in ("", ".", "..") for part in parts
    ):
        raise ConfigError(f"недопустимый путь ресурса: {path}")
    return path


def resolve_resource(declaration: object, *, owner: PackageIdentity) -> ResourceRef:
    if not isinstance(declaration, dict):
        raise ConfigError("декларация ресурса должна быть объектом")
    _keys = {str(key) for key in declaration}
    unknown = _keys - _DECLARATION_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля ресурса: {', '.join(sorted(unknown))}")
    missing = _DECLARATION_KEYS - _keys
    if missing:
        raise ConfigError(f"отсутствуют поля ресурса: {', '.join(sorted(missing))}")
    package = declaration["package"]
    if not isinstance(package, str) or not package:
        raise ConfigError("package ресурса должен быть непустой строкой")
    path = validate_resource_path(declaration["path"])
    media_type = declaration["media_type"]
    if not isinstance(media_type, str) or not media_type:
        raise ConfigError("media_type ресурса должен быть непустой строкой")
    if package not in (owner.distribution, owner.root_package):
        raise ConfigError(f"ресурс {path} принадлежит другой distribution: {package}")
    data = _read_verified_resource_bytes(package, path, owner)
    return ResourceRef(
        package=package,
        path=path,
        media_type=media_type,
        sha256=hashlib.sha256(data).hexdigest(),
    )
