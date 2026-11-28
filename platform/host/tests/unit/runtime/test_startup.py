import asyncio
from dataclasses import replace

import pytest

from application.runtime import composition
from application.runtime.lifecycle import RuntimeState
from infrastructure.container.runtime import Runtime
from infrastructure.runtime.lock import RuntimeLock
from infrastructure.runtime.trace import TraceStore
from tests.unit.runtime.conftest import (
    FakeClock,
    lifecycle_module,
    lc_table,
    profile_toml,
    read_trace,
    write_profile,
)
from tests.unit.runtime.test_supervisor import SMALL_HOST, advance_clock


def assert_unlocked(data_dir):
    probe = RuntimeLock(data_dir)
    probe.acquire()
    probe.release()


def assert_failed_epoch(runtime, data_dir, cause):
    store = read_trace(data_dir)
    try:
        epoch = store.read_epoch(runtime.epoch)
        assert epoch["finished_at"] is not None
        assert cause in epoch["fatal_cause"]
    finally:
        store.close()


def test_failed_lock_acquisition_marks_failed_and_keeps_existing_lock(tmp_path):
    profile = write_profile(tmp_path, profile_toml())
    data_dir = tmp_path / "data"
    owner = RuntimeLock(data_dir)
    owner.acquire()
    runtime = Runtime(profile=profile, data_dir=data_dir)
    try:
        with pytest.raises(RuntimeError, match="занят другим процессом"):
            asyncio.run(runtime.start())
        assert runtime.state is RuntimeState.FAILED
        assert "занят другим процессом" in runtime.fatal_cause
        with pytest.raises(RuntimeError, match="занят другим процессом"):
            RuntimeLock(data_dir).acquire()
    finally:
        owner.release()


@pytest.mark.parametrize(
    "phase",
    ["open_trace", "recover_interrupted", "load_instances", "install", "begin_epoch"],
)
def test_failure_before_open_releases_resources_and_marks_failed(
    tmp_path, fixtures, monkeypatch, phase
):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha")))
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)
    failure = RuntimeError(f"{phase} failed")

    def fail(*args, **kwargs):
        raise failure

    if phase in ("open_trace", "load_instances"):
        runtime._components = replace(runtime._components, **{phase: fail})
    elif phase == "install":
        monkeypatch.setattr(runtime._registry, phase, fail)
    else:
        monkeypatch.setattr(TraceStore, phase, fail)

    async def scenario():
        with pytest.raises(RuntimeError) as info:
            await runtime.start()
        assert info.value is failure
        assert runtime.state is RuntimeState.FAILED
        assert phase in runtime.fatal_cause
        assert runtime.ready is False
        assert runtime.snapshot is None
        await runtime.stop()
        assert not any(state["close"] for state in lc.STATE.values())
        if phase != "open_trace":
            store = read_trace(data_dir)
            try:
                assert store.read_events() == []
            finally:
                store.close()
        assert_unlocked(data_dir)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "phase", ["compute_revision", "build_snapshot", "set_snapshot"]
)
def test_metadata_or_snapshot_failure_rolls_back_once_and_records_original_failure(
    tmp_path, fixtures, monkeypatch, phase
):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(lc_table("alpha"), lc_table("beta", "close_fail")),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)
    failure = RuntimeError(f"{phase} failed")

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(
        TraceStore if phase == "set_snapshot" else composition, phase, fail
    )

    async def scenario():
        with pytest.raises(RuntimeError) as info:
            await runtime.start()
        assert info.value is failure
        assert runtime.state is RuntimeState.FAILED
        assert phase in runtime.fatal_cause
        assert "close не удался" not in runtime.fatal_cause
        assert runtime.ready is False
        assert runtime.snapshot is None
        await runtime.stop()
        await runtime.close()
        assert lc.CLOSE_ORDER == (["beta", "alpha"] if phase == "set_snapshot" else [])
        assert_failed_epoch(runtime, data_dir, phase)
        assert_unlocked(data_dir)

    asyncio.run(scenario())


@pytest.mark.parametrize("command", ["call", "run", "serve"])
def test_cli_startup_failure_closes_plugins_and_records_cause(
    tmp_path, fixtures, monkeypatch, capsys, command
):
    from infrastructure.cli import main

    lc = lifecycle_module()
    write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha"),
            entry="entry_plugin = 'alpha'\nentry_contract = 'fixture.lifecycle.v0'",
        ),
    )
    data_dir = tmp_path / "data"
    arguments = [
        command,
        "--profile",
        str(tmp_path / "profile.toml"),
        "--data-dir",
        str(data_dir),
    ]
    if command != "serve":
        input_file = tmp_path / "input.json"
        input_file.write_text("{}", encoding="utf-8")
        arguments.extend(["--input-file", str(input_file)])
    if command == "call":
        arguments.extend(["--plugin", "alpha", "--contract", "fixture.lifecycle.v0"])

    def fail(*args, **kwargs):
        raise RuntimeError("snapshot persistence failed")

    monkeypatch.setattr(TraceStore, "set_snapshot", fail)
    assert main(arguments) == 1
    assert "snapshot persistence failed" in capsys.readouterr().err
    assert lc.STATE["alpha"]["open"] == 1
    assert lc.CLOSE_ORDER == ["alpha"]
    store = read_trace(data_dir)
    try:
        epoch = store.read_last_epoch()
        assert epoch["finished_at"] is not None
        assert "snapshot persistence failed" in epoch["fatal_cause"]
        assert store.read_calls() == []
    finally:
        store.close()
    assert_unlocked(data_dir)


@pytest.mark.parametrize("phase", ["run_tasks", "starting", "running"])
def test_failure_after_ready_cancels_created_tasks_before_close(
    tmp_path, fixtures, monkeypatch, phase
):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha"), lc_table("beta")))
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)
    failure = RuntimeError(f"{phase} failed")
    tasks = []
    start_run_tasks = runtime._start_run_tasks
    enter = runtime._lifecycle.enter

    def start_then_fail(loaded):
        start_run_tasks(loaded)
        background = asyncio.create_task(asyncio.Event().wait())
        runtime._track_background(background)
        tasks.extend(runtime._background)
        if phase == "run_tasks":
            raise failure

    def enter_then_fail(state):
        enter(state)
        if state.value == phase:
            raise failure

    monkeypatch.setattr(runtime, "_start_run_tasks", start_then_fail)
    monkeypatch.setattr(runtime._lifecycle, "enter", enter_then_fail)

    async def scenario():
        with pytest.raises(RuntimeError) as info:
            await runtime.start()
        assert info.value is failure
        assert runtime.state is RuntimeState.FAILED
        assert runtime.ready is False
        assert runtime.snapshot is None
        assert tasks and all(task.cancelled() for task in tasks)
        await runtime.stop()
        assert lc.CLOSE_ORDER == ["beta", "alpha"]
        assert_failed_epoch(runtime, data_dir, phase)
        assert_unlocked(data_dir)

    asyncio.run(scenario())


def test_open_failure_rollback_timeout_keeps_lock_until_close_finishes(
    tmp_path, fixtures
):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha"),
            lc_table("beta", "close_hang"),
            lc_table("gamma", "open_fail"),
            lc_table("delta"),
            host=SMALL_HOST,
        ),
    )
    data_dir = tmp_path / "data"
    clock = FakeClock()
    runtime = Runtime(profile=profile, data_dir=data_dir, clock=clock)

    async def scenario():
        startup = asyncio.create_task(runtime.start())
        try:
            await advance_clock(clock, 5)
            with pytest.raises(RuntimeError, match="open не удался"):
                await asyncio.wait_for(asyncio.shield(startup), 1)
            cause = runtime.fatal_cause
            assert runtime.state is RuntimeState.FAILED
            assert "open не удался" in cause
            assert lc.CLOSE_ORDER == ["beta"]
            assert lc.STATE["gamma"]["close"] == 0
            assert lc.STATE["delta"]["open"] == 0
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(data_dir).acquire()
            assert runtime._trace is not None
        finally:
            lc.CLOSE_RELEASE.setdefault("beta", asyncio.Event()).set()
            if not startup.done():
                try:
                    await startup
                except RuntimeError:
                    pass
            await runtime.stop()
        assert lc.CLOSE_ORDER == ["beta", "alpha"]
        assert runtime.fatal_cause == cause
        assert_failed_epoch(runtime, data_dir, "open не удался")
        assert_unlocked(data_dir)

    asyncio.run(scenario())


@pytest.mark.parametrize("message", ["", "startup cancelled"])
def test_cancelled_start_rolls_back_only_completed_opens(tmp_path, fixtures, message):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha"), lc_table("beta", "open_wait"), lc_table("gamma")
        ),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)

    async def scenario():
        startup = asyncio.create_task(runtime.start())
        while "beta" not in lc.RELEASE:
            await asyncio.sleep(0)
        startup.cancel(message)
        with pytest.raises(asyncio.CancelledError, match=message):
            await startup
        assert runtime.state is RuntimeState.FAILED
        cause = message or "CancelledError"
        assert cause in runtime.fatal_cause
        await runtime.stop()
        assert lc.CLOSE_ORDER == ["alpha"]
        assert lc.STATE["gamma"]["open"] == 0
        assert_failed_epoch(runtime, data_dir, cause)
        assert_unlocked(data_dir)

    asyncio.run(scenario())


def test_rollback_waits_for_task_that_suppresses_cancel_before_closing(
    tmp_path, fixtures, monkeypatch
):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha"), host=SMALL_HOST))
    data_dir = tmp_path / "data"
    clock = FakeClock()
    runtime = Runtime(profile=profile, data_dir=data_dir, clock=clock)
    failure = RuntimeError("run setup failed")

    async def scenario():
        release = asyncio.Event()
        started = asyncio.Event()

        async def background():
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                raise

        task = asyncio.create_task(background())
        await started.wait()

        def start_then_fail(loaded):
            runtime._track_background(task)
            raise failure

        monkeypatch.setattr(runtime, "_start_run_tasks", start_then_fail)
        startup = asyncio.create_task(runtime.start())
        try:
            await advance_clock(clock, 5)
            with pytest.raises(RuntimeError) as info:
                await asyncio.wait_for(asyncio.shield(startup), 1)
            assert info.value is failure
            assert lc.CLOSE_ORDER == []
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(data_dir).acquire()
        finally:
            release.set()
            if not startup.done():
                try:
                    await startup
                except RuntimeError:
                    pass
            await runtime.stop()
            if not task.done():
                task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert lc.CLOSE_ORDER == ["alpha"]
        assert_failed_epoch(runtime, data_dir, "run setup failed")
        assert_unlocked(data_dir)

    asyncio.run(scenario())


def test_cancellation_during_rollback_preserves_failure_and_cleanup(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(lc_table("alpha", "close_hang"), lc_table("beta", "open_fail")),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)

    async def scenario():
        startup = asyncio.create_task(runtime.start())
        try:
            while "alpha" not in lc.CLOSE_RELEASE:
                await asyncio.sleep(0)
            startup.cancel()
            with pytest.raises(RuntimeError, match="open не удался"):
                await startup
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(data_dir).acquire()
        finally:
            lc.CLOSE_RELEASE.setdefault("alpha", asyncio.Event()).set()
            await runtime.stop()
        assert lc.CLOSE_ORDER == ["alpha"]
        assert runtime.state is RuntimeState.FAILED
        assert_failed_epoch(runtime, data_dir, "open не удался")
        assert_unlocked(data_dir)

    asyncio.run(scenario())
