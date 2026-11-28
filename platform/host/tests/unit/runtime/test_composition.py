import asyncio

from tests.unit.runtime.conftest import (
    open_test_runtime,
    plugin_table,
    profile_toml,
    write_profile,
)

CONTRACT = "fixture.echo.v0"

SERVICE_PROFILE = profile_toml(
    plugin_table(
        "alpha",
        "k3fix-installed",
        "k3fix_installed.plugin:create",
        config="{with_service = true}",
    )
)


def test_snapshot_shape_and_stamping(tmp_path, fixtures):
    profile = write_profile(tmp_path, SERVICE_PROFILE)
    runtime = open_test_runtime(tmp_path, profile)
    try:
        data = runtime.snapshot.to_json()
    finally:
        asyncio.run(runtime.close())
    assert set(data) == {"host_epoch", "revision", "instances"}
    assert len(data["instances"]) == 1
    instance = data["instances"][0]
    assert set(instance) == {
        "instance_id",
        "plugin_id",
        "factory",
        "artifact",
        "provides",
        "requires",
        "bindings",
        "contributions",
    }
    assert instance["provides"] == [CONTRACT]
    assert instance["requires"] == {}
    assert instance["bindings"] == {}
    contribution = instance["contributions"][0]
    assert "services" in contribution
    ref = contribution["services"][CONTRACT]
    assert ref["instance_id"] == "alpha"
    assert ref["contract"] == CONTRACT
    assert ref["host_epoch"] == data["host_epoch"]
    assert ref["catalog_revision"] == data["revision"]
    artifact = instance["artifact"]
    assert set(artifact) == {
        "distribution",
        "version",
        "root_package",
        "source_kind",
        "code_sha256",
        "wheel_sha256",
    }
    assert artifact["source_kind"] == "installed"


def test_snapshot_to_json_returns_fresh_copy(tmp_path, fixtures):
    profile = write_profile(tmp_path, SERVICE_PROFILE)
    runtime = open_test_runtime(tmp_path, profile)
    try:
        first = runtime.snapshot.to_json()
        first["instances"][0]["plugin_id"] = "mutated"
        assert runtime.snapshot.to_json()["instances"][0]["plugin_id"] == "fixture.echo"
    finally:
        asyncio.run(runtime.close())


def test_revision_stable_across_restart(tmp_path, fixtures):
    profile = write_profile(tmp_path, SERVICE_PROFILE)
    first = open_test_runtime(tmp_path, profile)
    try:
        data = first.snapshot.to_json()
    finally:
        asyncio.run(first.close())
    second = open_test_runtime(tmp_path, profile)
    try:
        other = second.snapshot.to_json()
    finally:
        asyncio.run(second.close())
    assert other["revision"] == data["revision"]
    assert other["host_epoch"] != data["host_epoch"]


def test_revision_ignores_host_settings(tmp_path, fixtures):
    first = open_test_runtime(tmp_path, write_profile(tmp_path, SERVICE_PROFILE))
    try:
        data = first.snapshot.to_json()
    finally:
        asyncio.run(first.close())
    text = (
        SERVICE_PROFILE
        + "[host]\ngrace_seconds = 42\ncancel_seconds = 1\nclose_seconds = 2\n"
    )
    other_profile = write_profile(tmp_path, text)
    second = open_test_runtime(tmp_path, other_profile)
    try:
        other = second.snapshot.to_json()
    finally:
        asyncio.run(second.close())
    assert other["revision"] == data["revision"]


def test_revision_changes_with_factory(tmp_path, fixtures):
    first = open_test_runtime(
        tmp_path,
        write_profile(
            tmp_path,
            profile_toml(
                plugin_table(
                    "alpha", "k3fix-installed", "k3fix_installed.plugin:create"
                )
            ),
        ),
    )
    try:
        data = first.snapshot.to_json()
    finally:
        asyncio.run(first.close())
    second = open_test_runtime(
        tmp_path,
        write_profile(
            tmp_path,
            profile_toml(
                plugin_table(
                    "alpha",
                    "k3fix-installed",
                    "k3fix_installed.broken:create_other_contract",
                )
            ),
        ),
    )
    try:
        other = second.snapshot.to_json()
    finally:
        asyncio.run(second.close())
    assert other["revision"] != data["revision"]


def test_revision_changes_with_plugin_config(tmp_path, fixtures):
    first = open_test_runtime(
        tmp_path,
        write_profile(
            tmp_path,
            profile_toml(
                plugin_table(
                    "alpha",
                    "k3fix-installed",
                    "k3fix_installed.plugin:create",
                    config="{marker = 1}",
                )
            ),
        ),
    )
    try:
        data = first.snapshot.to_json()
    finally:
        asyncio.run(first.close())
    second = open_test_runtime(
        tmp_path,
        write_profile(
            tmp_path,
            profile_toml(
                plugin_table(
                    "alpha",
                    "k3fix-installed",
                    "k3fix_installed.plugin:create",
                    config="{marker = 2}",
                )
            ),
        ),
    )
    try:
        other = second.snapshot.to_json()
    finally:
        asyncio.run(second.close())
    assert other["revision"] != data["revision"]
