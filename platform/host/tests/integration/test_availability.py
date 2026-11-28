"""Actual global lifecycle observations without changing failure policy."""

import asyncio

import pytest
from serafima_plugin_api import ServiceError

from application.runtime.lifecycle import RuntimeState
from infrastructure.container.runtime import Runtime
from tests.unit.runtime.conftest import (
    FakeClock,
    lifecycle_module,
    lc_table,
    profile_toml,
    write_profile,
)


def test_starting_ready_and_stopped_observations_are_immutable(tmp_path, fixtures):
    fixture = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "open_wait")))

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
        with pytest.raises(ServiceError) as caught:
            runtime.availability()
        assert caught.value.code == "not_ready"
        starting = asyncio.create_task(runtime.start())
        while not fixture.STATE.get("alpha", {}).get("open"):
            await asyncio.sleep(0)
        first = runtime.availability().to_json()
        assert first["areas"][0]["status"] == "starting"
        assert first["ready"] is False
        assert runtime.availability().to_json() == first
        fixture.RELEASE["alpha"].set()
        await starting
        ready = runtime.availability().to_json()
        assert ready["ready"] is True
        assert ready["resource_revision"] != first["resource_revision"]
        assert (
            runtime._registry.get("alpha").plugin.env.availability().to_json() == ready
        )
        ready["instances"].clear()
        assert len(runtime.availability().to_json()["instances"]) == 1
        await runtime.stop()
        stopped = runtime.availability().to_json()
        assert stopped["ready"] is False
        assert stopped["areas"] == [
            {
                "area_id": "runtime",
                "status": "unavailable",
                "cleanup": "complete",
                "cause": None,
            }
        ]
        assert runtime.availability().to_json() == stopped

    asyncio.run(scenario())


def test_global_failure_and_pending_close_keep_unknown_owner(tmp_path, fixtures):
    fixture = lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha", "close_hang")))
    clock = FakeClock()

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data", clock=clock)
        await runtime.start()
        ready = runtime.availability().to_json()
        run_task = next(iter(runtime._run_tasks))
        run_task.cancel()
        await runtime.wait_failure()
        assert runtime.state is RuntimeState.FAILED
        failed = runtime.availability().to_json()
        assert failed["resource_revision"] != ready["resource_revision"]
        assert failed["areas"][0] == {
            "area_id": "runtime",
            "status": "unavailable",
            "cleanup": "pending",
            "cause": None,
        }
        while "alpha" not in fixture.CLOSE_RELEASE:
            await asyncio.sleep(0)
        assert runtime.availability().to_json() == failed
        fixture.CLOSE_RELEASE["alpha"].set()
        await runtime.stop()
        final = runtime.availability().to_json()
        assert final["areas"][0]["cleanup"] == "complete"
        assert final["areas"][0]["cause"] is None
        assert final["resource_revision"] != failed["resource_revision"]

    asyncio.run(scenario())


def test_closing_and_close_failure_are_not_healthy(tmp_path, fixtures):
    fixture = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(lc_table("alpha", "close_hang"), lc_table("beta", "close_fail")),
    )

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
        await runtime.start()
        stopping = asyncio.create_task(runtime.stop())
        while "alpha" not in fixture.CLOSE_RELEASE:
            await asyncio.sleep(0)
        pending = runtime.availability().to_json()
        assert pending["ready"] is False
        assert pending["areas"][0]["cleanup"] == "pending"
        fixture.CLOSE_RELEASE["alpha"].set()
        await stopping
        final = runtime.availability().to_json()
        assert final["areas"][0]["cleanup"] == "failed"
        assert final["areas"][0]["cause"] is None
        assert runtime.state is RuntimeState.FAILED

    asyncio.run(scenario())
