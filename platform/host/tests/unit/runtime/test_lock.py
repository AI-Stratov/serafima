import asyncio

import pytest

from infrastructure.container.runtime import Runtime, open_runtime
from infrastructure.runtime.lock import RuntimeLock
from infrastructure.runtime.trace import TraceStore
from tests.unit.runtime.conftest import (
    plugin_table,
    profile_toml,
    write_profile,
)


def test_double_acquire_rejected(tmp_path):
    lock = RuntimeLock(tmp_path)
    lock.acquire()
    try:
        second = RuntimeLock(tmp_path)
        with pytest.raises(RuntimeError, match="занят"):
            second.acquire()
    finally:
        lock.release()


def test_release_allows_reacquire(tmp_path):
    lock = RuntimeLock(tmp_path)
    lock.acquire()
    lock.release()
    lock.acquire()
    lock.release()


def test_second_runtime_open_blocked(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    first = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    try:
        second = Runtime(profile=profile, data_dir=tmp_path / "data")
        with pytest.raises(RuntimeError):
            asyncio.run(second.open())
    finally:
        asyncio.run(first.close())
    third = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    asyncio.run(third.close())


def test_state_directory_created(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    runtime = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    try:
        assert (tmp_path / "data" / "state" / "alpha").is_dir()
    finally:
        asyncio.run(runtime.close())


def test_inspect_does_not_take_lock(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", fixtures.installed, "k3fix_installed.plugin:create")
        ),
    )
    runtime = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    try:
        store = TraceStore.open_inspect(tmp_path / "data" / "host.sqlite3")
        store.read_calls()
        store.close()
    finally:
        asyncio.run(runtime.close())
