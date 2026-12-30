import hashlib
import importlib.metadata
import importlib.util
import json
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Iterator
from pathlib import Path

import pytest

from serafima_plugin_api import (
    ConfigError,
    PackageIdentity,
    ResourceRef,
    identify_package,
    read_package_resource,
)

FIXTURE_PYPROJECT = """
[project]
name = "{name}"
version = "0.1.0"
description = "Artifact test fixture"
requires-python = ">=3.13,<3.14"

[build-system]
requires = ["poetry-core==2.2.1"]
build-backend = "poetry.core.masonry.api"

[tool.poetry]
packages = [{{ include = "{module}", from = "{from_dir}" }}]
"""


def _pip(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "pip", *args], check=True, capture_output=True
    )


@pytest.fixture(scope="module")
def reexport_installed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("k1-fixture-installed")
    module = "serafima_k1_reexport"
    (root / module).mkdir()
    (root / module / "__init__.py").write_text(
        "from serafima_plugin_api.context import CallContext\n\n__all__ = ['CallContext']\n",
        encoding="utf-8",
    )
    (root / module / "sub").mkdir()
    (root / module / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (root / module / "sub" / "inner.py").write_text("INNER = 1\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        FIXTURE_PYPROJECT.format(
            name="serafima-k1-reexport", module=module, from_dir="."
        ),
        encoding="utf-8",
    )
    _pip("install", "--quiet", str(root))
    yield root
    _pip("uninstall", "--yes", "--quiet", "serafima-k1-reexport")


@pytest.fixture(scope="module")
def editable_src(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("k1-fixture-editable")
    module = "serafima_k1_editable"
    (root / "src" / module).mkdir(parents=True)
    (root / "src" / module / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "src" / module / "sub").mkdir()
    (root / "src" / module / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / module / "sub" / "inner.py").write_text(
        "INNER = 1\n", encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        FIXTURE_PYPROJECT.format(
            name="serafima-k1-editable", module=module, from_dir="src"
        ),
        encoding="utf-8",
    )
    _pip("install", "--quiet", "-e", str(root))
    src = str(root / "src")
    sys.path.insert(0, src)
    importlib.invalidate_caches()
    yield root
    sys.path.remove(src)
    importlib.invalidate_caches()
    _pip("uninstall", "--yes", "--quiet", "serafima-k1-editable")


@pytest.fixture(scope="module")
def editable_shadow(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("k1-fixture-shadow")
    module = "k1_editable_review"
    (root / "src" / module).mkdir(parents=True)
    (root / "src" / module / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "src" / "alternate" / module).mkdir(parents=True)
    (root / "src" / "alternate" / module / "__init__.py").write_text(
        "VALUE = 2\n", encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        FIXTURE_PYPROJECT.format(
            name="serafima-k1-editable-shadow", module=module, from_dir="src"
        ),
        encoding="utf-8",
    )
    _pip("install", "--quiet", "-e", str(root))
    alternate = str(root / "src" / "alternate")
    sys.path.insert(0, alternate)
    importlib.invalidate_caches()
    yield root
    sys.path.remove(alternate)
    importlib.invalidate_caches()
    _pip("uninstall", "--yes", "--quiet", "serafima-k1-editable-shadow")


@pytest.fixture(scope="module")
def editable_symlink(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("k1-fixture-symlink")
    module = "k1_editable_symlink"
    (root / "src" / module).mkdir(parents=True)
    (root / "src" / module / "sub").mkdir()
    (root / "outside.py").write_text("VALUE = 99\n", encoding="utf-8")
    (root / "outside_sub.py").write_text("VALUE = 98\n", encoding="utf-8")
    (root / "src" / module / "__init__.py").symlink_to(root / "outside.py")
    (root / "src" / module / "sub" / "__init__.py").symlink_to(root / "outside_sub.py")
    (root / "pyproject.toml").write_text(
        FIXTURE_PYPROJECT.format(
            name="serafima-k1-editable-symlink", module=module, from_dir="src"
        ),
        encoding="utf-8",
    )
    _pip("install", "--quiet", "-e", str(root))
    src = str(root / "src")
    sys.path.insert(0, src)
    importlib.invalidate_caches()
    yield root
    sys.path.remove(src)
    importlib.invalidate_caches()
    _pip("uninstall", "--yes", "--quiet", "serafima-k1-editable-symlink")


@pytest.fixture(scope="module")
def editable_dir_link(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("k1-fixture-dir-link")
    module = "k1_editable_dir_link"
    (root / "outside_pkg" / "sub").mkdir(parents=True)
    (root / "outside_pkg" / "__init__.py").write_text("VALUE = 97\n", encoding="utf-8")
    (root / "outside_pkg" / "sub" / "__init__.py").write_text(
        "INNER = 97\n", encoding="utf-8"
    )
    (root / "src").mkdir()
    (root / "src" / module).symlink_to(root / "outside_pkg", target_is_directory=True)
    (root / "pyproject.toml").write_text(
        FIXTURE_PYPROJECT.format(
            name="serafima-k1-dir-link", module=module, from_dir="src"
        ),
        encoding="utf-8",
    )
    _pip("install", "--quiet", "-e", str(root))
    src = str(root / "src")
    sys.path.insert(0, src)
    importlib.invalidate_caches()
    yield root
    sys.path.remove(src)
    importlib.invalidate_caches()
    _pip("uninstall", "--yes", "--quiet", "serafima-k1-dir-link")


@pytest.fixture(scope="module")
def shared_review_package() -> Iterator[Path]:
    site_packages = Path(sysconfig.get_paths()["purelib"])
    package = site_packages / "k1_shared_review"
    package.mkdir()
    (package / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "foreign.txt").write_text("foreign\n", encoding="utf-8")
    dists = {
        "serafima_k1_shared_a-0.1.0.dist-info": (
            "serafima-k1-shared-a",
            "k1_shared_review/__init__.py,,\n",
        ),
        "serafima_k1_shared_b-0.1.0.dist-info": (
            "serafima-k1-shared-b",
            "k1_shared_review/foreign.txt,,\n",
        ),
    }
    for dirname, (name, record) in dists.items():
        dist_info = site_packages / dirname
        dist_info.mkdir()
        (dist_info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.1.0\n",
            encoding="utf-8",
        )
        (dist_info / "RECORD").write_text(record, encoding="utf-8")
    yield package
    shutil.rmtree(package)
    for dirname in dists:
        shutil.rmtree(site_packages / dirname)


def test_identify_installed_fixture(reexport_installed: Path) -> None:
    identity = identify_package("serafima-k1-reexport", "serafima_k1_reexport")
    assert identity.distribution == "serafima-k1-reexport"
    assert identity.version == "0.1.0"
    assert identity.root_package == "serafima_k1_reexport"
    assert identity.source_kind == "installed"
    assert identity.wheel_sha256 is None
    assert len(identity.code_sha256) == 64


def test_identify_installed_submodule(reexport_installed: Path) -> None:
    root_identity = identify_package("serafima-k1-reexport", "serafima_k1_reexport")
    nested = identify_package("serafima-k1-reexport", "serafima_k1_reexport.sub.inner")
    assert nested.root_package == "serafima_k1_reexport"
    assert nested.source_kind == "installed"
    assert nested.code_sha256 == root_identity.code_sha256
    assert nested == root_identity


def test_identify_editable_fixture(editable_src: Path) -> None:
    identity = identify_package("serafima-k1-editable", "serafima_k1_editable")
    assert identity.source_kind == "editable"
    assert identity.root_package == "serafima_k1_editable"
    assert (editable_src / "src" / "serafima_k1_editable").is_dir()


def test_identify_own_package_matches_install_style() -> None:
    identity = identify_package("serafima-plugin-api", "serafima_plugin_api")
    raw = importlib.metadata.distribution("serafima-plugin-api").read_text(
        "direct_url.json"
    )
    editable = (
        raw is not None and json.loads(raw).get("dir_info", {}).get("editable") is True
    )
    assert identity.distribution == "serafima-plugin-api"
    assert identity.version == "0.1.1"
    assert identity.root_package == "serafima_plugin_api"
    assert identity.source_kind == ("editable" if editable else "installed")
    assert identity.wheel_sha256 is None


def test_code_digest_stable_across_calls_and_module_entries() -> None:
    first = identify_package("serafima-plugin-api", "serafima_plugin_api")
    second = identify_package("serafima-plugin-api", "serafima_plugin_api.artifacts")
    assert first.code_sha256 == second.code_sha256
    assert first == second


def test_identify_foreign_module_rejected() -> None:
    with pytest.raises(ConfigError):
        identify_package("serafima-plugin-api", "pytest")


def test_identify_missing_distribution_rejected() -> None:
    with pytest.raises(ConfigError):
        identify_package("serafima-plugin-not-installed", "serafima_plugin_api")


def test_identify_module_ownership_is_checked_per_module(
    reexport_installed: Path,
) -> None:
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-reexport", "serafima_plugin_api.context")
    with pytest.raises(ConfigError):
        identify_package("serafima-plugin-api", "serafima_k1_reexport")
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-reexport", "serafima_k1_reexport.missing")


def test_reexport_semantics_caller_checks_actual_module(
    reexport_installed: Path,
) -> None:
    import serafima_k1_reexport

    assert serafima_k1_reexport.CallContext.__module__ == "serafima_plugin_api.context"
    reexport_owner = identify_package("serafima-k1-reexport", "serafima_k1_reexport")
    assert reexport_owner.source_kind == "installed"
    actual_owner = identify_package(
        "serafima-plugin-api", serafima_k1_reexport.CallContext.__module__
    )
    assert actual_owner.distribution == "serafima-plugin-api"
    with pytest.raises(ConfigError):
        identify_package(
            "serafima-k1-reexport", serafima_k1_reexport.CallContext.__module__
        )


def test_read_package_resource_positive() -> None:
    import serafima_plugin_api.context as context_module

    data = Path(context_module.__file__).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    owner = identify_package("serafima-plugin-api", "serafima_plugin_api")
    for package in (owner.distribution, owner.root_package):
        ref = ResourceRef(
            package=package,
            path="context.py",
            media_type="text/x-python",
            sha256=digest,
        )
        assert read_package_resource(ref, owner) == data


def test_read_package_resource_negatives() -> None:
    owner = identify_package("serafima-plugin-api", "serafima_plugin_api")
    digest = hashlib.sha256(b"other").hexdigest()
    bad_refs = [
        ResourceRef("serafima-plugin-api", "../etc/passwd", "text/plain", digest),
        ResourceRef("serafima-plugin-api", "a/../context.py", "text/plain", digest),
        ResourceRef("serafima-plugin-api", "/etc/passwd", "text/plain", digest),
        ResourceRef("serafima-plugin-api", "sub//context.py", "text/plain", digest),
        ResourceRef("pytest", "context.py", "text/plain", digest),
        ResourceRef("serafima-plugin-api", "context.py", "text/plain", "ff" * 32),
        ResourceRef("serafima-plugin-api", "missing.py", "text/plain", digest),
    ]
    for ref in bad_refs:
        with pytest.raises(ConfigError):
            read_package_resource(ref, owner)


def test_read_package_resource_requires_record_membership(
    shared_review_package: Path,
) -> None:
    owner = identify_package("serafima-k1-shared-a", "k1_shared_review")
    assert owner.source_kind == "installed"
    init_bytes = (shared_review_package / "__init__.py").read_bytes()
    foreign_bytes = (shared_review_package / "foreign.txt").read_bytes()
    own = ResourceRef(
        package="serafima-k1-shared-a",
        path="__init__.py",
        media_type="text/x-python",
        sha256=hashlib.sha256(init_bytes).hexdigest(),
    )
    assert read_package_resource(own, owner) == init_bytes
    foreign = ResourceRef(
        package="serafima-k1-shared-a",
        path="foreign.txt",
        media_type="text/plain",
        sha256=hashlib.sha256(foreign_bytes).hexdigest(),
    )
    with pytest.raises(ConfigError):
        read_package_resource(foreign, owner)
    shadow_owner = PackageIdentity(
        distribution="serafima-k1-shared-b",
        version="0.1.0",
        root_package="k1_shared_review",
        source_kind="installed",
        code_sha256=owner.code_sha256,
        wheel_sha256=None,
    )
    mirrored = ResourceRef(
        package="serafima-k1-shared-b",
        path="__init__.py",
        media_type="text/x-python",
        sha256=hashlib.sha256(init_bytes).hexdigest(),
    )
    with pytest.raises(ConfigError):
        read_package_resource(mirrored, shadow_owner)


def test_identify_editable_symlink_outside_source_rejected(
    editable_symlink: Path,
) -> None:
    for module in ("k1_editable_symlink", "k1_editable_symlink.sub"):
        spec = importlib.util.find_spec(module)
        assert spec is not None and spec.origin is not None
        assert Path(spec.origin).is_symlink()
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-editable-symlink", "k1_editable_symlink")
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-editable-symlink", "k1_editable_symlink.sub")


def test_identify_editable_directory_link_outside_source_rejected(
    editable_dir_link: Path,
) -> None:
    for module in ("k1_editable_dir_link", "k1_editable_dir_link.sub"):
        spec = importlib.util.find_spec(module)
        assert spec is not None and spec.origin is not None
        assert (
            not Path(spec.origin)
            .resolve()
            .is_relative_to((editable_dir_link / "src").resolve())
        )
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-dir-link", "k1_editable_dir_link")
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-dir-link", "k1_editable_dir_link.sub")


def test_identify_editable_shadow_copy_rejected(
    editable_src: Path, editable_shadow: Path
) -> None:
    with pytest.raises(ConfigError):
        identify_package("serafima-k1-editable-shadow", "k1_editable_review")
    root_identity = identify_package("serafima-k1-editable", "serafima_k1_editable")
    nested = identify_package("serafima-k1-editable", "serafima_k1_editable.sub.inner")
    assert nested.source_kind == "editable"
    assert nested.root_package == "serafima_k1_editable"
    assert nested.code_sha256 == root_identity.code_sha256


def test_file_uri_to_path_handles_posix_encoded_and_windows_uris(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import nturl2path
    import serafima_plugin_api.artifacts as artifacts_mod

    assert artifacts_mod._file_uri_to_path("https://example.com/pkg") is None
    assert artifacts_mod._file_uri_to_path("file:///tmp/my%20plugin") == Path(
        "/tmp/my plugin"
    )
    assert artifacts_mod._file_uri_to_path("file://localhost/tmp/plugin") == Path(
        "/tmp/plugin"
    )
    monkeypatch.setattr(artifacts_mod, "url2pathname", nturl2path.url2pathname)
    win_path = artifacts_mod._file_uri_to_path("file:///D:/a/serafima/serafima")
    assert win_path is not None
    assert str(win_path) == r"D:\a\serafima\serafima"
