import asyncio

import pytest
from serafima_plugin_api import ServiceError

from infrastructure.container.runtime import Runtime
from application.runtime.lifecycle import RuntimeState
from tests.unit.runtime.conftest import (
    FakeClock,
    lifecycle_module,
    lc_table,
    profile_toml,
    read_trace,
    write_profile,
)
from tests.unit.runtime.test_trace import FailOnUpdate

CONTRACT = "fixture.lifecycle.v0"


def test_spawn_crash_is_fatal_and_readiness_drops(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "spawn_crash")))
    clock = FakeClock()

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await runtime.start()
        assert (await runtime.invoke("alpha", CONTRACT, {"n": 1})) == {"spawned": True}
        cause = await runtime.wait_failure()
        assert "фоновая задача упала" in cause
        assert runtime.state is RuntimeState.FAILED
        assert runtime.ready is False
        with pytest.raises(ServiceError) as info:
            await runtime.invoke("alpha", CONTRACT, {"n": 2})
        assert info.value.code == "runtime_stopping"
        await runtime.stop()
        store = read_trace(tmp_path / "data")
        epoch = store.read_epoch(runtime.epoch)
        store.close()
        assert "фоновая задача упала" in str(epoch["fatal_cause"])

    asyncio.run(scenario())


def test_run_early_exit_is_fatal(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "run_exit")))
    clock = FakeClock()

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await runtime.start()
        cause = await runtime.wait_failure()
        assert "run завершился" in cause
        assert runtime.state is RuntimeState.FAILED
        assert runtime.ready is False
        await runtime.stop()

    asyncio.run(scenario())


def test_unexpected_run_task_cancel_is_fatal(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "echo")))
    clock = FakeClock()

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await runtime.start()
        assert runtime.state is RuntimeState.RUNNING
        run_task = next(iter(runtime._run_tasks))
        run_task.cancel()
        cause = await runtime.wait_failure()
        assert "отменён вне остановки" in cause
        assert runtime.state is RuntimeState.FAILED
        await runtime.stop()
        store = read_trace(tmp_path / "data")
        epoch = store.read_epoch(runtime.epoch)
        store.close()
        assert "отменён вне остановки" in str(epoch["fatal_cause"])

    asyncio.run(scenario())


def test_restart_after_fatal_new_epoch_without_handler_retry(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "spawn_crash")))
    clock = FakeClock()

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await runtime.start()
        await runtime.invoke("alpha", CONTRACT, {"n": 1})
        await runtime.wait_failure()
        assert lc.STATE["alpha"]["calls"] == 1
        await runtime.stop()
        first_epoch = runtime.epoch

        restarted = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await restarted.start()
        assert restarted.state is RuntimeState.RUNNING
        assert restarted.ready is True
        assert restarted.epoch != first_epoch
        assert lc.STATE["alpha"]["calls"] == 1
        await restarted.close()

    asyncio.run(scenario())


def test_restart_marks_lost_terminal_write_interrupted(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", "wait_release"),
            host="[host]\ngrace_seconds = 5.0\ncancel_seconds = 1.0\nclose_seconds = 1.0\n",
        ),
    )
    clock = FakeClock()

    async def scenario():
        try:
            runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
            await runtime.start()
            call = asyncio.create_task(runtime.invoke("alpha", CONTRACT, {"n": 1}))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            runtime._trace._conn = FailOnUpdate(runtime._trace._conn)
            stop_task = asyncio.create_task(runtime.stop())
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert runtime.state is RuntimeState.DRAINING
            clock.advance(100)
            await asyncio.wait_for(stop_task, 5)
            assert runtime.state is RuntimeState.FAILED
            with pytest.raises(asyncio.CancelledError):
                await call
            assert lc.STATE["alpha"]["calls"] == 1

            restarted = Runtime(
                profile=profile, data_dir=tmp_path / "data", clock=clock
            )
            await restarted.start()
            assert restarted.state is RuntimeState.RUNNING
            assert restarted.ready is True
            assert lc.STATE["alpha"]["calls"] == 1
            store = read_trace(tmp_path / "data")
            states = sorted(item["state"] for item in store.read_calls())
            store.close()
            assert states == ["interrupted"]
            await restarted.close()
        finally:
            lc.RELEASE["alpha"].set()

    asyncio.run(scenario())
