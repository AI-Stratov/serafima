import hashlib
import zipfile
from pathlib import Path

import pytest

from conftest import CONTRIBUTIONS_TOML, DOC_PATH, MANIFEST_PATH, ROOT_PACKAGE
from serafima_plugin_api import (
    ConfigError,
    PackageIdentity,
    ResourceRef,
    read_package_resource,
)
from serafima_plugin_sdk import load_contributions, resolve_resource

DOC_TEXT = "# Формат текста\n\nСправка тестового плагина.\n"
DOC_BYTES = DOC_TEXT.encode("utf-8")


def _declaration(path: str, package: str = ROOT_PACKAGE) -> dict[str, str]:
    return {"package": package, "path": path, "media_type": "text/markdown"}


def _wheel_bytes(unpacked_wheel: Path) -> bytes:
    wheel = next(unpacked_wheel.parent.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        return archive.read(f"{ROOT_PACKAGE}/{DOC_PATH}")


def test_resolves_resource_from_editable(
    editable_owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    owner = editable_owner()
    ref = resolve_resource(_declaration(DOC_PATH), owner=owner)
    assert ref.path == DOC_PATH
    assert ref.sha256 == hashlib.sha256(DOC_BYTES).hexdigest()
    assert read_package_resource(ref, owner) == DOC_BYTES


def test_resource_path_traversal_rejected(editable_owner) -> None:
    owner = editable_owner()
    for path in ("../outside/basics.md", "/etc/basics.md", "resources//basics.md"):
        with pytest.raises(ConfigError, match="недопустимый путь"):
            resolve_resource(_declaration(path), owner=owner)


def test_missing_resource_rejected(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="не найден"):
        resolve_resource(_declaration("resources/docs/usage/missing.md"), owner=owner)


def test_foreign_package_resource_rejected(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="другой distribution"):
        resolve_resource(_declaration(DOC_PATH, package="other-package"), owner=owner)


def test_unknown_resource_fields_rejected(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="неизвестные поля ресурса"):
        resolve_resource({**_declaration(DOC_PATH), "sha256": "0" * 64}, owner=owner)


def test_manifest_resource_traversal_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace(
            f'path = "{DOC_PATH}"', 'path = "../outside/basics.md"'
        )
    )
    with pytest.raises(ConfigError, match="недопустимый путь"):
        load_contributions(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_reads_resource_from_installed_wheel(
    installed_owner: PackageIdentity,
    unpacked_wheel: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    ref = resolve_resource(_declaration(DOC_PATH), owner=installed_owner)
    assert ref.sha256 == hashlib.sha256(_wheel_bytes(unpacked_wheel)).hexdigest()
    assert read_package_resource(ref, installed_owner) == _wheel_bytes(unpacked_wheel)


def test_digest_mismatch_rejected(installed_owner: PackageIdentity) -> None:
    bad = ResourceRef(
        package=ROOT_PACKAGE,
        path=DOC_PATH,
        media_type="text/markdown",
        sha256="0" * 64,
    )
    with pytest.raises(ConfigError, match="digest"):
        read_package_resource(bad, installed_owner)
