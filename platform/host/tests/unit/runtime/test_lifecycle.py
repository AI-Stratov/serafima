import asyncio

import pytest
from serafima_plugin_api import ConfigError, ServiceError

from infrastructure.container.runtime import Runtime
from application.runtime.lifecycle import Lifecycle, RuntimeState, admission_error
from tests.unit.runtime.conftest import (
    NoRunTasksRuntime,
    lifecycle_module,
    lc_table,
    plugin_table,
    profile_toml,
    write_profile,
)

CONTRACT = "fixture.lifecycle.v0"


def test_admission_error_covers_all_states():
    for state in RuntimeState:
        if state is RuntimeState.RUNNING:
            assert admission_error(state, False) is None
        elif state in (
            RuntimeState.DRAINING,
            RuntimeState.STOPPING,
            RuntimeState.STOPPED,
            RuntimeState.FAILED,
        ):
            assert admission_error(state, False) == "runtime_stopping"
        else:
            assert admission_error(state, False) == "not_ready"
        assert admission_error(state, True) is None


def test_invalid_transition_rejected_and_ready_tracks_state():
    lifecycle = Lifecycle()
    with pytest.raises(ConfigError):
        lifecycle.enter(RuntimeState.RUNNING)
    lifecycle.enter(RuntimeState.LOADING)
    assert lifecycle.ready is False
    lifecycle.enter(RuntimeState.READY)
    assert lifecycle.ready is True
    lifecycle.enter(RuntimeState.DRAINING)
    assert lifecycle.ready is False


def test_fail_keeps_first_cause():
    lifecycle = Lifecycle()
    lifecycle.enter(RuntimeState.LOADING)
    lifecycle.fail("первая причина")
    lifecycle.fail("вторая причина")
    assert lifecycle.fatal_cause == "первая причина"
    assert lifecycle.state is RuntimeState.FAILED


def test_states_from_new_to_stopped(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha")))
    runtime = NoRunTasksRuntime(profile=profile, data_dir=tmp_path / "data")
    assert runtime.state is RuntimeState.NEW
    assert runtime.ready is False
    with pytest.raises(ServiceError) as info:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
    assert info.value.code == "not_ready"
    asyncio.run(runtime.start())
    assert runtime.state is RuntimeState.RUNNING
    assert runtime.ready is True
    assert runtime.snapshot is not None
    asyncio.run(runtime.close())
    assert runtime.state is RuntimeState.STOPPED
    assert runtime.ready is False
    with pytest.raises(ServiceError) as stopped:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
    assert stopped.value.code == "runtime_stopping"


def test_second_start_rejected(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(tmp_path, profile_toml(lc_table("alpha")))
    runtime = NoRunTasksRuntime(profile=profile, data_dir=tmp_path / "data")
    asyncio.run(runtime.start())
    with pytest.raises(ConfigError):
        asyncio.run(runtime.start())
    asyncio.run(runtime.close())
    with pytest.raises(ConfigError):
        asyncio.run(runtime.start())


def test_root_invoke_rejected_during_drain_child_allowed(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha", "wait_release"),
            lc_table("beta", "child", requires_dep=True, bindings="{dep = 'alpha'}"),
        ),
    )

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
        await runtime.start()
        parent = asyncio.create_task(runtime.invoke("beta", CONTRACT, {"n": 1}))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        stop_task = asyncio.create_task(runtime.stop())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert runtime.state is RuntimeState.DRAINING
        with pytest.raises(ServiceError) as info:
            await runtime.invoke("alpha", CONTRACT, {"n": 2})
        assert info.value.code == "runtime_stopping"
        lc.RELEASE["alpha"].set()
        result = await asyncio.wait_for(parent, 5)
        assert result == {"child": {"released": True, "echo": {"from": "child"}}}
        await asyncio.wait_for(stop_task, 5)
        assert runtime.state is RuntimeState.STOPPED
        assert runtime.fatal_cause is None

    asyncio.run(scenario())


def test_runtime_stopping_observed_in_handler_not_fatal(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha"),
            lc_table(
                "beta", "drain_probe", requires_dep=True, bindings="{dep = 'alpha'}"
            ),
        ),
    )

    async def scenario():
        runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
        await runtime.start()
        call = asyncio.create_task(runtime.invoke("beta", CONTRACT, {"n": 1}))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        stop_task = asyncio.create_task(runtime.stop())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert runtime.state is RuntimeState.DRAINING
        lc.RELEASE["beta"].set()
        result = await asyncio.wait_for(call, 5)
        assert result == {"observed": "runtime_stopping"}
        await asyncio.wait_for(stop_task, 5)
        assert runtime.state is RuntimeState.STOPPED
        assert runtime.fatal_cause is None

    asyncio.run(scenario())


def test_startup_rollback_closes_opened_in_reverse(tmp_path, fixtures):
    lc = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            lc_table("alpha"),
            lc_table("beta", "open_fail"),
            lc_table("gamma"),
        ),
    )
    runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
    with pytest.raises(RuntimeError, match="open не удался"):
        asyncio.run(runtime.start())
    assert runtime.state is RuntimeState.FAILED
    assert runtime.ready is False
    assert lc.STATE["alpha"]["open"] == 1
    assert lc.STATE["alpha"]["close"] == 1
    assert lc.STATE["beta"]["open"] == 1
    assert lc.STATE["beta"]["close"] == 0
    assert lc.STATE["gamma"]["open"] == 0
    with pytest.raises(ServiceError) as info:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
    assert info.value.code == "runtime_stopping"
    with pytest.raises(RuntimeError, match="open не удался"):
        asyncio.run(Runtime(profile=profile, data_dir=tmp_path / "data").start())


def test_invoke_unknown_instance_after_stop_is_runtime_stopping(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create")
        ),
    )
    runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
    asyncio.run(runtime.start())
    asyncio.run(runtime.close())
    with pytest.raises(ServiceError) as info:
        asyncio.run(runtime.invoke("missing", CONTRACT, {}))
    assert info.value.code == "runtime_stopping"
