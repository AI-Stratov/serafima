from __future__ import annotations

import hashlib
import subprocess
import zipfile
from email.parser import BytesParser
from importlib.resources import files
from pathlib import Path

from serafima_plugin_api import ConfigError, PackageIdentity, identify_package
from serafima_plugin_sdk import load_manifest

from .check import PluginBlock, read_block


def build_project(project: Path, poetry: str) -> Path:
    block = read_block(project)
    identity = identify_package(block.distribution, block.package)
    _run_poetry(poetry, project)
    wheel = _find_wheel(project, block)
    _check_wheel(wheel, block, identity)
    return wheel


def _run_poetry(poetry: str, project: Path) -> None:
    executable = Path(poetry)
    if not executable.is_absolute():
        raise ConfigError(f"путь к Poetry должен быть абсолютным: {poetry}")
    if not executable.is_file():
        raise ConfigError(f"Poetry не найден: {poetry}")
    completed = subprocess.run(
        [poetry, "build", "--format", "wheel"],
        cwd=project,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        details = (completed.stderr or completed.stdout).strip()
        raise ConfigError(f"poetry build не удался:\n{details}")


def _find_wheel(project: Path, block: PluginBlock) -> Path:
    dist = project / "dist"
    pattern = f"{block.distribution.replace('-', '_')}-{block.version}-*.whl"
    candidates = sorted(dist.glob(pattern), key=lambda path: path.stat().st_mtime)
    if not candidates:
        raise ConfigError(f"wheel не найден в {dist}: {pattern}")
    return candidates[-1]


def _check_wheel(wheel: Path, block: PluginBlock, identity: PackageIdentity) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        _check_metadata(archive, block)
        manifest_entry = f"{block.package}/{block.manifest}"
        if manifest_entry not in names:
            raise ConfigError(f"манифест отсутствует в wheel: {block.manifest}")
        installed_manifest = (
            files(block.package).joinpath(*block.manifest.split("/")).read_bytes()
        )
        _compare_digest(archive, manifest_entry, installed_manifest)
        contributions = load_manifest(block.package, block.manifest, owner=identity)
        for contribution in contributions:
            for ref in contribution.resources:
                entry = f"{block.package}/{ref.path}"
                if entry not in names:
                    raise ConfigError(f"ресурс отсутствует в wheel: {ref.path}")
                installed = (
                    files(block.package).joinpath(*ref.path.split("/")).read_bytes()
                )
                _compare_digest(archive, entry, installed)


def _check_metadata(archive: zipfile.ZipFile, block: PluginBlock) -> None:
    entry = f"{block.distribution.replace('-', '_')}-{block.version}.dist-info/METADATA"
    try:
        raw = archive.read(entry)
    except KeyError as exc:
        raise ConfigError(f"METADATA отсутствует в wheel: {entry}") from exc
    metadata = BytesParser().parsebytes(raw)
    name = metadata.get("Name")
    version = metadata.get("Version")
    if name != block.distribution or version != block.version:
        raise ConfigError(
            f"metadata wheel не совпадает с pyproject: {name} {version}"
            f" вместо {block.distribution} {block.version}"
        )


def _compare_digest(archive: zipfile.ZipFile, entry: str, installed: bytes) -> None:
    if (
        hashlib.sha256(archive.read(entry)).digest()
        != hashlib.sha256(installed).digest()
    ):
        raise ConfigError(f"файл в wheel отличается от установленного пакета: {entry}")
