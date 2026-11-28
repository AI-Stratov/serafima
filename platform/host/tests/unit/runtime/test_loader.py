import asyncio

import pytest
from serafima_plugin_api import ConfigError, identify_package

from infrastructure.runtime.loader import parse_artifact_manifest
from tests.unit.runtime.conftest import (
    open_test_runtime,
    plugin_table,
    profile_toml,
    write_profile,
)

CONTRACT = "fixture.echo.v0"


def single(plugin: str):
    return profile_toml(plugin)


def test_missing_distribution(tmp_path):
    profile = write_profile(
        tmp_path,
        single(plugin_table("alpha", "no-such-dist", "no_such_dist.plugin:create")),
    )
    with pytest.raises(ConfigError, match="не установлена"):
        open_test_runtime(tmp_path, profile)


def test_foreign_distribution_rejected(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(plugin_table("alpha", fixtures.other, "k3fix_installed.plugin:create")),
    )
    with pytest.raises(ConfigError, match="не доказана"):
        open_test_runtime(tmp_path, profile)


def test_installed_origin(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    try:
        artifact = runtime.snapshot.to_json()["instances"][0]["artifact"]
    finally:
        asyncio.run(runtime.close())
    assert artifact["source_kind"] == "installed"
    assert artifact["root_package"] == "k3fix_installed"
    assert artifact["wheel_sha256"] is None


def test_editable_origin(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table("alpha", fixtures.editable, "k3fix_editable.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    try:
        artifact = runtime.snapshot.to_json()["instances"][0]["artifact"]
    finally:
        asyncio.run(runtime.close())
    assert artifact["source_kind"] == "editable"
    assert artifact["root_package"] == "k3fix_editable"


def test_api_mismatch(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha", fixtures.installed, "k3fix_installed.broken:create_wrong_api"
            )
        ),
    )
    with pytest.raises(ConfigError, match="api_version"):
        open_test_runtime(tmp_path, profile)


def test_sync_handler_rejected(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha", fixtures.installed, "k3fix_installed.broken:create_sync"
            )
        ),
    )
    with pytest.raises(ConfigError, match="async"):
        open_test_runtime(tmp_path, profile)


def test_missing_binding_for_requires(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha",
                fixtures.installed,
                "k3fix_installed.plugin:create",
                config="{requires_dep = true}",
            )
        ),
    )
    with pytest.raises(ConfigError, match="нет binding"):
        open_test_runtime(tmp_path, profile)


def test_extra_binding(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create"),
            plugin_table(
                "beta",
                fixtures.installed,
                "k3fix_installed.plugin:create",
                bindings="{dep = 'alpha'}",
            ),
        ),
    )
    with pytest.raises(ConfigError, match="лишний binding"):
        open_test_runtime(tmp_path, profile)


def test_binding_wrong_contract(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                fixtures.installed,
                "k3fix_installed.broken:create_other_contract",
            ),
            plugin_table(
                "beta",
                fixtures.installed,
                "k3fix_installed.plugin:create",
                config="{requires_dep = true}",
                bindings="{dep = 'alpha'}",
            ),
        ),
    )
    with pytest.raises(ConfigError, match="не предоставляет"):
        open_test_runtime(tmp_path, profile)


def test_binding_unknown_instance(tmp_path):
    with pytest.raises(ConfigError, match="неизвестный экземпляр"):
        write_profile(
            tmp_path,
            single(
                plugin_table(
                    "alpha",
                    "k3fix-installed",
                    "k3fix_installed.plugin:create",
                    bindings="{dep = 'missing'}",
                )
            ),
        )


def test_plugin_id_conflict_across_packages(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create"),
            plugin_table("beta", fixtures.other, "k3fix_other.plugin:create"),
        ),
    )
    with pytest.raises(ConfigError, match="занят другим пакетом"):
        open_test_runtime(tmp_path, profile)


def test_same_plugin_id_same_package(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create"),
            plugin_table(
                "beta",
                fixtures.installed,
                "k3fix_installed.plugin:create",
                config=f'{{plugin_id = "fixture.echo2", contract = "{CONTRACT}"}}',
            ),
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    try:
        assert len(runtime.snapshot.to_json()["instances"]) == 2
    finally:
        asyncio.run(runtime.close())


def _manifest_raw(identity, *, version="0.1.0", code=None, wheel="a" * 64):
    return {
        "manifest_version": 1,
        "packages": [
            {
                "distribution": "k3fix-installed",
                "version": version,
                "wheel_filename": "k3fix_installed-0.1.0-py3-none-any.whl",
                "wheel_sha256": wheel,
                "code_sha256": identity.code_sha256 if code is None else code,
            }
        ],
    }


def test_manifest_accepts_matching_digest(tmp_path, fixtures):
    identity = identify_package(fixtures.installed, "k3fix_installed.plugin")
    manifest = parse_artifact_manifest(_manifest_raw(identity))
    profile = write_profile(
        tmp_path,
        single(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile, manifest=_manifest_raw(identity))
    try:
        artifact = runtime.snapshot.to_json()["instances"][0]["artifact"]
    finally:
        asyncio.run(runtime.close())
    assert artifact["wheel_sha256"] == "a" * 64
    assert artifact["code_sha256"] == identity.code_sha256
    assert manifest is not None


def test_manifest_rejects_changed_code_same_version(tmp_path, fixtures):
    identity = identify_package(fixtures.installed, "k3fix_installed.plugin")
    profile = write_profile(
        tmp_path,
        single(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    with pytest.raises(ConfigError, match="code digest"):
        open_test_runtime(
            tmp_path, profile, manifest=_manifest_raw(identity, code="b" * 64)
        )


def test_manifest_rejects_version_mismatch(tmp_path, fixtures):
    identity = identify_package(fixtures.installed, "k3fix_installed.plugin")
    profile = write_profile(
        tmp_path,
        single(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    with pytest.raises(ConfigError, match="не совпала"):
        open_test_runtime(
            tmp_path, profile, manifest=_manifest_raw(identity, version="0.2.0")
        )


def test_manifest_requires_profile_distribution(tmp_path, fixtures):
    identity = identify_package(fixtures.installed, "k3fix_installed.plugin")
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create"),
            plugin_table("beta", fixtures.other, "k3fix_other.plugin:create"),
        ),
    )
    with pytest.raises(ConfigError, match="manifest"):
        open_test_runtime(tmp_path, profile, manifest=_manifest_raw(identity))


def test_bad_contribution_validate(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha",
                fixtures.installed,
                "k3fix_installed.broken:create_bad_contribution",
            )
        ),
    )
    with pytest.raises(ConfigError, match="сломанный вклад"):
        open_test_runtime(tmp_path, profile)


def test_contribution_without_validate(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha", fixtures.installed, "k3fix_installed.broken:create_no_validate"
            )
        ),
    )
    with pytest.raises(ConfigError, match="validate"):
        open_test_runtime(tmp_path, profile)


def test_service_contracts_must_be_published(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha",
                fixtures.installed,
                "k3fix_installed.broken:create_unknown_service",
            )
        ),
    )
    with pytest.raises(ConfigError, match="неопубликованный контракт"):
        open_test_runtime(tmp_path, profile)


def test_non_json_contribution_payload(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha",
                fixtures.installed,
                "k3fix_installed.broken:create_non_json_payload",
            )
        ),
    )
    with pytest.raises(ConfigError, match="JSON"):
        open_test_runtime(tmp_path, profile)


def test_provides_copied_at_load(tmp_path, fixtures):
    from k3fix_installed import broken

    profile = write_profile(
        tmp_path,
        single(
            plugin_table(
                "alpha", fixtures.installed, "k3fix_installed.broken:create_mutating"
            )
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    plugin = broken.CREATED[-1]
    plugin.provides["sneaky.v0"] = plugin.provides["fixture.mutating.v0"]
    plugin.requires["sneaky"] = "sneaky.v0"
    try:
        instance = runtime.snapshot.to_json()["instances"][0]
    finally:
        broken.CREATED.clear()
        asyncio.run(runtime.close())
    assert instance["provides"] == ["fixture.mutating.v0"]
    assert instance["requires"] == {}


def test_manifest_parse_rejects_unknown_fields():
    with pytest.raises(ConfigError):
        parse_artifact_manifest({"manifest_version": 1, "packages": [], "extra": 1})
    with pytest.raises(ConfigError):
        parse_artifact_manifest({"manifest_version": True, "packages": []})
    with pytest.raises(ConfigError):
        parse_artifact_manifest(
            {
                "manifest_version": 1,
                "packages": [
                    {
                        "distribution": "a",
                        "version": "1",
                        "wheel_filename": "a.whl",
                        "wheel_sha256": "x",
                        "code_sha256": "y",
                        "extra": "z",
                    }
                ],
            }
        )
    with pytest.raises(ConfigError):
        parse_artifact_manifest(
            {
                "manifest_version": 1,
                "packages": [
                    {
                        "distribution": "a",
                        "version": "1",
                        "wheel_filename": "a.whl",
                        "wheel_sha256": "x",
                        "code_sha256": "y",
                    },
                    {
                        "distribution": "a",
                        "version": "1",
                        "wheel_filename": "a.whl",
                        "wheel_sha256": "x",
                        "code_sha256": "y",
                    },
                ],
            }
        )
