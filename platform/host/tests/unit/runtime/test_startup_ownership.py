import asyncio
import json
import os
import time

import pytest

from application.runtime.lifecycle import RuntimeState
from application.runtime.ports import TraceWriteError
from infrastructure.container.runtime import Runtime
from infrastructure.runtime.lock import RuntimeLock
from infrastructure.runtime.owner import CleanupPending, run_owned
from infrastructure.runtime.trace import TraceStore
from tests.unit.runtime.conftest import (
    FakeClock,
    lifecycle_module,
    lc_table,
    profile_toml,
    write_profile,
)
from tests.unit.runtime.test_supervisor import SMALL_HOST, advance_clock
from tests.unit.runtime.test_cli import _cli_process, _finalize_process


@pytest.mark.parametrize(
    "mode", ["external_stop", "event_failure", "suppressed_cancel"]
)
def test_shutdown_waits_for_open_quiescence(tmp_path, fixtures, monkeypatch, mode):
    lc = lifecycle_module()
    behavior = {
        "external_stop": "open_cleanup_wait",
        "event_failure": "open_emit_cleanup",
        "suppressed_cancel": "open_cancel_suppressed",
    }[mode]
    profile = write_profile(
        tmp_path,
        profile_toml(lc_table("alpha"), lc_table("beta", behavior), host=SMALL_HOST),
    )
    data_dir = tmp_path / "data"
    clock = FakeClock()
    runtime = Runtime(profile=profile, data_dir=data_dir, clock=clock)

    def fail(*args, **kwargs):
        raise TraceWriteError("opening event failed")

    monkeypatch.setattr(TraceStore, "emit_event", fail)

    async def scenario():
        startup = asyncio.create_task(runtime.start())
        try:
            waiting = lc.SUPPRESS_RELEASE if mode == "event_failure" else lc.RELEASE
            while "beta" not in waiting:
                await asyncio.sleep(0)
            stopping = asyncio.create_task(runtime.stop())
            await advance_clock(clock, 5)
            await asyncio.wait_for(stopping, 1)
            assert runtime.state is RuntimeState.FAILED
            assert not runtime._startup_task.done()
            assert runtime.cleanup_pending
            assert runtime._trace is not None
            assert lc.STATE["alpha"]["close"] == 0
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(data_dir).acquire()
            cause = runtime.fatal_cause
            if mode == "event_failure":
                assert "opening event failed" in cause
        finally:
            lc.RELEASE.setdefault("beta", asyncio.Event()).set()
            lc.SUPPRESS_RELEASE.setdefault("beta", asyncio.Event()).set()
            try:
                await asyncio.wait_for(startup, 1)
            except (asyncio.CancelledError, RuntimeError) as exc:
                if mode == "event_failure":
                    assert isinstance(exc, TraceWriteError)
                    assert str(exc) == "opening event failed"
            await runtime.stop()
        assert lc.CLOSE_ORDER == (
            ["beta", "alpha"] if mode == "suppressed_cancel" else ["alpha"]
        )
        assert runtime.fatal_cause == cause
        with RuntimeLock(data_dir):
            pass

    asyncio.run(scenario())


def test_stop_requested_before_startup_opens_is_not_lost(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "open_wait")))
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)

    async def scenario():
        started, stopped = await asyncio.gather(
            runtime.start(), runtime.stop(), return_exceptions=True
        )
        assert isinstance(started, asyncio.CancelledError)
        assert stopped is None
        assert runtime.state is RuntimeState.FAILED
        assert runtime._trace is None
        assert lc.STATE["alpha"]["open"] == 1
        assert lc.STATE["alpha"]["close"] == 0
        with RuntimeLock(data_dir):
            pass

    asyncio.run(scenario())


def test_failed_start_owner_finishes_slow_rollback_before_loop_teardown(
    tmp_path, fixtures
):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", close_delay=0.05),
            lc_table("beta", close_delay=0.05),
            lc_table("gamma", "open_fail"),
            host="[host]\nclose_seconds = 0.005\n",
        ),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)
    with pytest.raises(RuntimeError, match="open не удался"):
        run_owned(runtime.start(), lambda: runtime, profile.host.grace_seconds)
    assert (data_dir / "state/alpha/close_finished").is_file()
    assert (data_dir / "state/beta/close_finished").is_file()
    assert runtime._trace is None
    with RuntimeLock(data_dir):
        pass


def test_async_caller_drains_failed_start_in_its_own_loop(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", close_delay=0.05),
            lc_table("beta", "open_fail"),
            host="[host]\nclose_seconds = 0.005\n",
        ),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)

    async def scenario():
        with pytest.raises(RuntimeError, match="open не удался") as info:
            await runtime.start()
        assert runtime.startup_error is info.value
        assert runtime.cleanup_pending
        assert await runtime.drain_startup_cleanup(1)
        assert not runtime.cleanup_pending
        assert runtime.state is RuntimeState.FAILED

    asyncio.run(scenario())
    assert (data_dir / "state/alpha/close_finished").is_file()
    with RuntimeLock(data_dir):
        pass


@pytest.mark.parametrize("kind", ["startup", "background"])
def test_owned_drain_continues_after_requested_task_cancellation(
    tmp_path, fixtures, monkeypatch, kind
):
    lc = lifecycle_module()
    plugins = [lc_table("alpha")]
    if kind == "startup":
        plugins.append(lc_table("beta", "open_cleanup_wait"))
    profile = write_profile(
        tmp_path,
        profile_toml(*plugins, host="[host]\ncancel_seconds = 0.005\n"),
    )
    data_dir = tmp_path / "data"
    runtime = Runtime(profile=profile, data_dir=data_dir)

    async def scenario():
        if kind == "startup":
            startup = asyncio.create_task(runtime.start())
            while "beta" not in lc.RELEASE:
                await asyncio.sleep(0)
            await runtime.stop()
            lc.SUPPRESS_RELEASE["beta"].set()
            with pytest.raises(asyncio.CancelledError):
                await startup
        else:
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

            def fail(loaded):
                runtime._track_background(task)
                raise RuntimeError("run setup failed")

            monkeypatch.setattr(runtime, "_start_run_tasks", fail)
            with pytest.raises(RuntimeError, match="run setup failed"):
                await runtime.start()
            release.set()

    try:
        run_owned(scenario(), lambda: runtime, 0.2)
    except CleanupPending as pending:
        pending.runner.run(runtime.stop())
        pending.runner.close()
        raise
    assert not runtime.cleanup_pending
    assert runtime.state is RuntimeState.FAILED
    assert lc.CLOSE_ORDER == ["alpha"]
    with RuntimeLock(data_dir):
        pass


def test_embedding_main_transfers_live_pending_owner_without_process_exit(
    tmp_path, fixtures, monkeypatch
):
    from infrastructure.cli import main

    lc = lifecycle_module()
    write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", "close_hang"),
            lc_table("beta", "open_fail"),
            host="[host]\ngrace_seconds = 0.01\nclose_seconds = 0.005\n",
        ),
    )
    data_dir = tmp_path / "data"

    def forbidden_exit(code):
        raise AssertionError("embedding must not exit its process")

    monkeypatch.setattr(os, "_exit", forbidden_exit)
    with pytest.raises(CleanupPending) as info:
        main(
            [
                "serve",
                "--profile",
                str(tmp_path / "profile.toml"),
                "--data-dir",
                str(data_dir),
            ]
        )
    pending = info.value
    owner_loop = pending.runner.get_loop()
    try:
        assert str(pending.first_cause) == "open не удался"
        assert pending.runtime.startup_error is pending.first_cause
        assert pending.runtime.state is RuntimeState.FAILED
        assert pending.runtime.cleanup_pending
        assert not pending.runner.get_loop().is_closed()
        with pytest.raises(RuntimeError, match="занят другим процессом"):
            RuntimeLock(data_dir).acquire()
        assert pending.drain(0.01) is False
        with pytest.raises(RuntimeError, match="исходный event loop"):
            asyncio.run(pending.runtime.stop())
    finally:
        lc.CLOSE_RELEASE["alpha"].set()
        assert pending.drain(1)
    assert owner_loop.is_closed()
    assert pending.drain(0)
    assert not pending.runtime.cleanup_pending
    assert lc.CLOSE_ORDER == ["alpha"]
    with RuntimeLock(data_dir):
        pass


@pytest.mark.parametrize("command", ["call", "run", "serve", "serve_http"])
def test_cli_startup_failure_finishes_slow_close_before_loop_teardown(
    tmp_path, fixtures, command
):
    lifecycle_module()
    write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", close_delay=0.05),
            lc_table("beta", close_delay=0.05),
            lc_table("gamma", "open_fail"),
            host="[host]\nclose_seconds = 0.005\n",
            entry="entry_plugin = 'alpha'\nentry_contract = 'fixture.lifecycle.v0'",
        ),
    )
    data_dir = tmp_path / "data"
    arguments = ["serve" if command == "serve_http" else command]
    if command == "serve_http":
        arguments.extend(["--http", "--host", "127.0.0.1", "--port", "0"])
    if command not in ("serve", "serve_http"):
        input_file = tmp_path / "input.json"
        input_file.write_text("{}", encoding="utf-8")
        arguments.extend(["--input-file", str(input_file)])
    if command == "call":
        arguments.extend(["--plugin", "alpha", "--contract", "fixture.lifecycle.v0"])
    process = _cli_process(tmp_path / "profile.toml", data_dir, *arguments)
    try:
        assert process.wait(timeout=5) == 1
    finally:
        _finalize_process(process)
    diagnostics = process.stderr.read().decode()
    assert (
        "startup_cleanup_pending" if command == "serve_http" else "open не удался"
    ) in diagnostics
    assert (data_dir / "state/alpha/close_finished").is_file()
    assert (data_dir / "state/beta/close_finished").is_file()
    assert "Task was destroyed" not in diagnostics
    assert "Event loop is closed" not in diagnostics
    assert "different loop" not in diagnostics
    with RuntimeLock(data_dir):
        pass


@pytest.mark.parametrize("command", ["call", "run", "serve", "serve_http"])
def test_cli_uncooperative_startup_cleanup_exits_after_bounded_drain(
    tmp_path, fixtures, command
):
    lifecycle_module()
    canary = "startup-exception-secret-canary"
    write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", "close_uncooperative"),
            lc_table("beta", "open_fail", open_error=canary),
            host="[host]\ngrace_seconds = 0.2\nclose_seconds = 0.01\n",
            entry="entry_plugin = 'alpha'\nentry_contract = 'fixture.lifecycle.v0'",
        ),
    )
    data_dir = tmp_path / "data"
    arguments = ["serve" if command == "serve_http" else command]
    if command == "serve_http":
        arguments.extend(["--http", "--host", "127.0.0.1", "--port", "0"])
    if command not in ("serve", "serve_http"):
        input_file = tmp_path / "input.json"
        input_file.write_text("{}", encoding="utf-8")
        arguments.extend(["--input-file", str(input_file)])
    if command == "call":
        arguments.extend(["--plugin", "alpha", "--contract", "fixture.lifecycle.v0"])
    process = _cli_process(tmp_path / "profile.toml", data_dir, *arguments)
    try:
        deadline = time.monotonic() + 5
        while not (data_dir / "state/alpha/close_started").is_file():
            assert process.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.005)
        with pytest.raises(RuntimeError, match="занят другим процессом"):
            RuntimeLock(data_dir).acquire()
        assert process.wait(timeout=5) == 1
    finally:
        _finalize_process(process)
    diagnostics = process.stderr.read().decode()
    assert (
        "startup_cleanup_pending phase=startup cause_type=RuntimeError" in diagnostics
    )
    assert canary not in diagnostics
    assert "Task was destroyed" not in diagnostics
    assert "Event loop is closed" not in diagnostics
    assert "different loop" not in diagnostics
    with RuntimeLock(data_dir):
        pass


@pytest.mark.parametrize("behavior", ["echo", "fail_call"])
def test_successful_start_with_failed_shutdown_does_not_use_startup_exit(
    tmp_path, fixtures, behavior
):
    lifecycle_module()
    write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", behavior),
            lc_table("beta", "close_hang"),
            host="[host]\ngrace_seconds = 0.01\nclose_seconds = 0.005\n",
        ),
    )
    data_dir = tmp_path / "data"
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    process = _cli_process(
        tmp_path / "profile.toml",
        data_dir,
        "call",
        "--plugin",
        "alpha",
        "--contract",
        "fixture.lifecycle.v0",
        "--input-file",
        str(input_file),
    )
    try:
        assert process.wait(timeout=5) == 1
    finally:
        _finalize_process(process)
    payload = json.loads(process.stdout.read().decode())
    assert ("result" if behavior == "echo" else "error") in payload
    diagnostics = process.stderr.read().decode()
    assert "ошибка остановки runtime:" in diagnostics
    assert "startup_cleanup_pending phase=startup" not in diagnostics
    assert "shutdown_cleanup_pending phase=shutdown" in diagnostics
    assert "Task was destroyed" not in diagnostics
    assert "Event loop is closed" not in diagnostics
