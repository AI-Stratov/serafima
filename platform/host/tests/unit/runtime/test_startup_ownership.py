import asyncio

import pytest

from application.runtime.lifecycle import RuntimeState
from application.runtime.ports import TraceWriteError
from infrastructure.container.runtime import Runtime
from infrastructure.runtime.lock import RuntimeLock
from infrastructure.runtime.trace import TraceStore
from tests.unit.runtime.conftest import (
    FakeClock,
    lifecycle_module,
    lc_table,
    profile_toml,
    write_profile,
)
from tests.unit.runtime.test_supervisor import SMALL_HOST, advance_clock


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
