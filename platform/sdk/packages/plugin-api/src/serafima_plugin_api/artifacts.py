from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
from importlib.resources import as_file, files
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlparse
from urllib.request import url2pathname

from .contributions import PackageIdentity, ResourceRef
from .errors import ConfigError


def _module_candidates(module_name: str) -> list[str]:
    base = module_name.replace(".", "/")
    return [f"{base}.py", f"{base}/__init__.py"]


def _file_uri_to_path(url: str) -> Path | None:
    parsed = urlparse(url)
    if parsed.scheme != "file":
        return None
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        return Path(url2pathname(f"//{parsed.netloc}{parsed.path}"))
    return Path(url2pathname(parsed.path))


def _editable_source(dist: importlib.metadata.Distribution) -> Path | None:
    raw = dist.read_text("direct_url.json")
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if (
        not isinstance(data, dict)
        or (data.get("dir_info") or {}).get("editable") is not True
    ):
        return None
    return _file_uri_to_path(str(data.get("url", "")))


def _installed_module_path(
    dist: importlib.metadata.Distribution, candidates: list[str]
) -> tuple[str, Path] | None:
    recorded = {item.as_posix(): item for item in (dist.files or [])}
    for relative in candidates:
        item = recorded.get(relative)
        if item is not None:
            return relative, Path(str(dist.locate_file(item)))
    return None


def _root_of_installed(module_file: Path, relative: str) -> Path:
    root_dir = module_file.parent
    for _ in range(len(PurePosixPath(relative).parts) - 2):
        root_dir = root_dir.parent
    return root_dir


def _code_digest(root_dir: Path) -> str:
    sources = sorted(
        path for path in root_dir.rglob("*.py") if "__pycache__" not in path.parts
    )
    digest = hashlib.sha256()
    for path in sources:
        digest.update(path.relative_to(root_dir).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def identify_package(distribution_name: str, module_name: str) -> PackageIdentity:
    try:
        dist = importlib.metadata.distribution(distribution_name)
    except importlib.metadata.PackageNotFoundError as exc:
        raise ConfigError(f"distribution не установлена: {distribution_name}") from exc

    parts = module_name.split(".")
    root_package = parts[0]
    candidates = _module_candidates(module_name)
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError) as exc:
        raise ConfigError(f"модуль не импортируется: {module_name}") from exc
    origin = Path(str(spec.origin)) if spec is not None and spec.origin else None

    installed = _installed_module_path(dist, candidates)
    source_kind: Literal["installed", "editable"]
    if (
        installed is not None
        and origin is not None
        and origin.resolve() == installed[1].resolve()
        and installed[1].is_file()
    ):
        root_dir = _root_of_installed(installed[1], installed[0])
        source_kind = "installed"
    else:
        source = _editable_source(dist)
        src_root = source / "src" if source is not None else None
        module_file = None
        if src_root is not None and (src_root / root_package).is_dir():
            for relative in candidates:
                found = src_root / relative
                if found.is_file():
                    module_file = found
                    break
        if (
            src_root is None
            or module_file is None
            or origin is None
            or origin.resolve() != module_file.resolve()
            or not origin.resolve().is_relative_to((src_root / root_package).resolve())
            or not (src_root / root_package)
            .resolve()
            .is_relative_to(src_root.resolve())
        ):
            raise ConfigError(
                f"принадлежность {module_name} к {distribution_name} не доказана"
            )
        root_dir = src_root / root_package
        source_kind = "editable"

    if not (root_dir / "__init__.py").is_file():
        raise ConfigError(f"корневой пакет не найден: {root_package}")
    return PackageIdentity(
        distribution=str(dist.metadata["Name"]),
        version=dist.version,
        root_package=root_package,
        source_kind=source_kind,
        code_sha256=_code_digest(root_dir),
        wheel_sha256=None,
    )


def read_verified_resource_bytes(
    package: str, path: str, owner: PackageIdentity
) -> bytes:
    if package not in (owner.distribution, owner.root_package):
        raise ConfigError(f"ресурс {path} не принадлежит {owner.distribution}")
    parts = path.split("/")
    if PurePosixPath(path).is_absolute() or any(
        part in ("", ".", "..") for part in parts
    ):
        raise ConfigError(f"недопустимый путь ресурса: {path}")
    try:
        anchor = files(owner.root_package)
        with as_file(anchor) as root_dir, as_file(anchor.joinpath(*parts)) as file_path:
            root_path = Path(root_dir).resolve()
            resolved = Path(file_path).resolve()
    except (
        ModuleNotFoundError,
        FileNotFoundError,
        NotADirectoryError,
        IsADirectoryError,
    ) as exc:
        raise ConfigError(f"ресурс не найден: {path}") from exc
    if not resolved.is_relative_to(root_path) or not resolved.is_file():
        raise ConfigError(f"ресурс не найден: {path}")
    try:
        dist = importlib.metadata.distribution(owner.distribution)
    except importlib.metadata.PackageNotFoundError as exc:
        raise ConfigError(f"distribution не установлена: {owner.distribution}") from exc
    if owner.source_kind == "installed":
        recorded = {
            Path(str(dist.locate_file(item))).resolve() for item in dist.files or []
        }
        if resolved not in recorded:
            raise ConfigError(f"ресурс {path} не принадлежит {owner.distribution}")
    else:
        source = _editable_source(dist)
        allowed = (source / "src" / owner.root_package).resolve() if source else None
        if allowed is None or not resolved.is_relative_to(allowed):
            raise ConfigError(f"ресурс {path} не принадлежит {owner.distribution}")
    try:
        return resolved.read_bytes()
    except OSError as exc:
        raise ConfigError(f"ресурс не читается: {path}") from exc


def read_package_resource(ref: ResourceRef, owner: PackageIdentity) -> bytes:
    data = read_verified_resource_bytes(ref.package, ref.path, owner)
    if hashlib.sha256(data).hexdigest() != ref.sha256.lower():
        raise ConfigError(f"digest ресурса не совпал: {ref.path}")
    return data
