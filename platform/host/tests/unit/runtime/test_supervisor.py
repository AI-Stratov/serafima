import asyncio

import pytest
from serafima_plugin_api import ServiceError

from infrastructure.container.runtime import Runtime
from application.runtime.lifecycle import RuntimeState
from infrastructure.runtime.lock import RuntimeLock
from tests.unit.runtime.conftest import (
    FakeClock,
    call_trace,
    lifecycle_module,
    lc_table,
    profile_toml,
    read_trace,
    write_profile,
)

CONTRACT = "fixture.lifecycle.v0"

SMALL_HOST = "[host]\ngrace_seconds = 5.0\ncancel_seconds = 1.0\nclose_seconds = 1.0\n"


async def settle_stop(runtime, stop_task, state):
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert runtime.state is state


def release_all(lc, instance="alpha"):
    lc.RELEASE.setdefault(instance, asyncio.Event()).set()
    lc.SUPPRESS_RELEASE.setdefault(instance, asyncio.Event()).set()
    lc.CLOSE_RELEASE.setdefault(instance, asyncio.Event()).set()


async def advance_clock(clock, seconds, turns=8):

    for _ in range(turns):
        await asyncio.sleep(0)
    clock.advance(seconds)


def test_grace_waits_for_active_call_without_timeout(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path, profile_toml(lc_table("alpha", "wait_release"), host=SMALL_HOST)
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            call = asyncio.create_task(runtime.invoke("alpha", CONTRACT, {"n": 1}))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            stop_task = asyncio.create_task(runtime.stop())
            await settle_stop(runtime, stop_task, RuntimeState.DRAINING)
            lc.RELEASE["alpha"].set()
            assert (await asyncio.wait_for(call, 5))["released"] is True
            await asyncio.wait_for(stop_task, 5)
            assert runtime.state is RuntimeState.STOPPED
            assert clock.now == 0.0
        finally:
            release_all(lc)

    asyncio.run(scenario())


def test_drain_releases_finished_and_cancels_hanging_on_deadline(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", "wait_release"),
            lc_table("beta", "wait_release"),
            host=SMALL_HOST,
        ),
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            first = asyncio.create_task(runtime.invoke("alpha", CONTRACT, {"n": 1}))
            second = asyncio.create_task(runtime.invoke("beta", CONTRACT, {"n": 2}))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            stop_task = asyncio.create_task(runtime.stop())
            await settle_stop(runtime, stop_task, RuntimeState.DRAINING)
            lc.RELEASE["alpha"].set()
            assert await asyncio.wait_for(first, 5) == {
                "released": True,
                "echo": {"n": 1},
            }
            clock.advance(100)
            await asyncio.wait_for(stop_task, 5)
            assert runtime.state is RuntimeState.STOPPED
            with pytest.raises(asyncio.CancelledError):
                await second
            calls = call_trace(read_trace(tmp_path / "data"))
            states = {call["provider_instance"]: call["state"] for call in calls}
            assert states == {"alpha": "succeeded", "beta": "cancelled"}
        finally:
            release_all(lc, "alpha")
            release_all(lc, "beta")

    asyncio.run(scenario())


def test_cancel_timeout_defers_shutdown_and_records_cancelled(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path, profile_toml(lc_table("alpha", "suppress_cancel"), host=SMALL_HOST)
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            call = asyncio.create_task(runtime.invoke("alpha", CONTRACT, {"n": 1}))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            stop_task = asyncio.create_task(runtime.stop())
            await settle_stop(runtime, stop_task, RuntimeState.DRAINING)
            clock.advance(100)
            await advance_clock(clock, 5)
            await asyncio.wait_for(stop_task, 5)
            assert runtime.state is RuntimeState.FAILED
            assert "shutdown_failed" in (runtime.fatal_cause or "")
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(tmp_path / "data").acquire()
            lc.SUPPRESS_RELEASE["alpha"].set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(call, 5)
            await asyncio.sleep(0.05)
            probe = RuntimeLock(tmp_path / "data")
            probe.acquire()
            probe.release()
            calls = call_trace(read_trace(tmp_path / "data"))
            assert calls[0]["state"] == "cancelled"
        finally:
            release_all(lc)

    asyncio.run(scenario())


def test_close_timeout_defers_until_close_completes(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path, profile_toml(lc_table("alpha", "close_hang"), host=SMALL_HOST)
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            stop_task = asyncio.create_task(runtime.stop())
            await settle_stop(runtime, stop_task, RuntimeState.STOPPING)
            with pytest.raises(ServiceError) as info:
                await runtime.invoke("alpha", CONTRACT, {})
            assert info.value.code == "runtime_stopping"
            clock.advance(100)
            await advance_clock(clock, 5)
            await asyncio.wait_for(stop_task, 5)
            assert runtime.state is RuntimeState.FAILED
            assert "close_seconds" in (runtime.fatal_cause or "")
            assert lc.STATE["alpha"]["close"] == 1
            with pytest.raises(RuntimeError, match="занят другим процессом"):
                RuntimeLock(tmp_path / "data").acquire()
            lc.CLOSE_RELEASE["alpha"].set()
            await asyncio.sleep(0.05)
            assert lc.STATE["alpha"]["close"] == 1
            probe = RuntimeLock(tmp_path / "data")
            probe.acquire()
            probe.release()
        finally:
            release_all(lc)

    asyncio.run(scenario())


def test_stop_is_idempotent_and_closes_once(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha")))
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            await asyncio.gather(runtime.stop(), runtime.stop())
            assert runtime.state is RuntimeState.STOPPED
            assert lc.STATE["alpha"]["close"] == 1
            await runtime.stop()
            await runtime.close()
            assert lc.STATE["alpha"]["close"] == 1
            assert runtime.state is RuntimeState.STOPPED
        finally:
            release_all(lc)

    asyncio.run(scenario())


def test_epoch_keeps_shutdown_failed_cause(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path, profile_toml(lc_table("alpha", "close_hang"), host=SMALL_HOST)
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            stop_task = asyncio.create_task(runtime.stop())
            await settle_stop(runtime, stop_task, RuntimeState.STOPPING)
            clock.advance(100)
            await advance_clock(clock, 5)
            await asyncio.wait_for(stop_task, 5)
            lc.CLOSE_RELEASE["alpha"].set()
            await asyncio.sleep(0.05)
            store = read_trace(tmp_path / "data")
            epoch = store.read_epoch(runtime.epoch)
            store.close()
            assert "close_seconds" in str(epoch["fatal_cause"])
        finally:
            release_all(lc)

    asyncio.run(scenario())


def test_race_cancels_pending_when_cancelled():
    from application.runtime.supervisor import _race

    async def scenario():
        slow = asyncio.create_task(asyncio.sleep(10))
        race_task = asyncio.create_task(_race(slow))
        await asyncio.sleep(0)
        race_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await race_task
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert slow.cancelled()

    asyncio.run(scenario())
