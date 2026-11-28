"""Opt-in area failures retain cleanup while independent calls continue."""

import asyncio
from dataclasses import replace

import pytest
from serafima_plugin_api import ServiceError

from domain.runtime.profile import FailureArea, FailureAreas
from infrastructure.container.runtime import Runtime
from tests.unit.runtime.conftest import (
    lifecycle_module,
    lc_table,
    profile_toml,
    write_profile,
)

CONTRACT = "fixture.lifecycle.v0"


def profile(tmp_path, main="echo", work="echo", optional=None):
    tables = [
        lc_table("main", main, requires_dep=True, bindings="{dep = 'work'}"),
        lc_table("work", work),
    ]
    if optional is not None:
        tables.append(lc_table("optional", optional))
    value = write_profile(tmp_path, profile_toml(*tables))
    main_ids = ("main", "optional") if optional is not None else ("main",)
    return replace(
        value,
        host=replace(value.host, cancel_seconds=0.01, close_seconds=0.01),
        failure_areas=FailureAreas(
            "main-area",
            (
                FailureArea("main-area", main_ids, ("main",)),
                FailureArea("work-area", ("work",), ("work",)),
            ),
        ),
    )


async def until(check):
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("Lifecycle did not settle")


def instance(runtime, name):
    return next(
        row
        for row in runtime.availability().to_json()["instances"]
        if row["instance_id"] == name
    )


@pytest.mark.parametrize(
    "behavior,cause",
    [
        ("run_crash", "worker_failed"),
        ("run_exit", "worker_ended"),
        ("open_fail", "startup_failed"),
    ],
)
def test_work_failure_keeps_main_ready_and_rejects_new_work_before_dispatch(
    tmp_path, fixtures, behavior, cause
):
    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, work=behavior), data_dir=tmp_path / "data"
        )
        await runtime.start()
        try:
            await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert runtime.ready
            assert runtime.availability().to_json()["ready"]
            assert instance(runtime, "work")["cause"] == {
                "code": cause,
                "instance_id": "work",
            }
            assert (await runtime.invoke("main", CONTRACT, {"later": True}))[
                "echo"
            ] == {"later": True}
            with pytest.raises(ServiceError) as caught:
                await runtime.invoke("work", CONTRACT, {})
            assert caught.value.code == "area_unavailable"
            assert lc.STATE["work"]["calls"] == 0
            revision = runtime.snapshot.revision
            assert runtime.availability().to_json() == runtime.availability().to_json()
            assert runtime.snapshot.revision == revision
        finally:
            await runtime.stop()
        assert not runtime.cleanup_pending
        assert lc.CLOSE_ORDER.count("work") == 1

    asyncio.run(scenario())


def test_noncritical_worker_failure_disables_only_its_instance(tmp_path, fixtures):
    lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, optional="run_crash"), data_dir=tmp_path / "data"
        )
        await runtime.start()
        try:
            await until(lambda: instance(runtime, "optional")["cleanup"] == "complete")
            assert runtime.availability().to_json()["areas"][0]["status"] == "available"
            with pytest.raises(ServiceError) as caught:
                await runtime.invoke("optional", CONTRACT, {})
            assert caught.value.code == "instance_unavailable"
            assert (await runtime.invoke("main", CONTRACT, {}))["instance"] == "main"
            assert (await runtime.invoke("work", CONTRACT, {}))["instance"] == "work"
        finally:
            await runtime.stop()

    asyncio.run(scenario())


def test_targeted_cancellation_marks_cross_area_call_before_cancel_and_next_main_call_works(
    tmp_path, fixtures
):
    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, main="child", work="wait_release"),
            data_dir=tmp_path / "data",
        )
        await runtime.start()
        first = asyncio.create_task(runtime.invoke("main", CONTRACT, {}))
        try:
            await until(lambda: lc.STATE["work"]["calls"] == 1)
            work_run = next(
                task
                for task in runtime._run_tasks
                if runtime._task_owners[task] == "work"
            )
            work_run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert runtime.ready
            assert runtime.fatal_cause is None
            main = runtime._registry.get("main").plugin
            main.behavior = "echo"
            assert (await runtime.invoke("main", CONTRACT, {"second": True}))[
                "echo"
            ] == {"second": True}
            assert all(
                not task.done()
                for task in runtime._run_tasks
                if runtime._task_owners[task] == "main"
            )
        finally:
            await runtime.stop()

    asyncio.run(scenario())


def test_noncooperative_call_is_retained_and_closed_only_after_real_completion(
    tmp_path, fixtures
):
    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, work="suppress_cancel"),
            data_dir=tmp_path / "data",
        )
        await runtime.start()
        first = asyncio.create_task(runtime.invoke("work", CONTRACT, {}))
        try:
            await until(lambda: lc.STATE["work"]["calls"] == 1)
            next(
                task
                for task in runtime._run_tasks
                if runtime._task_owners[task] == "work"
            ).cancel()
            await asyncio.sleep(0.03)
            assert not first.done()
            assert instance(runtime, "work")["cleanup"] == "pending"
            assert lc.STATE["work"]["close"] == 0
            assert (await runtime.invoke("main", CONTRACT, {}))["instance"] == "main"
            lc.SUPPRESS_RELEASE["work"].set()
            with pytest.raises(asyncio.CancelledError):
                await first
            await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert lc.STATE["work"]["close"] == 1
        finally:
            lc.SUPPRESS_RELEASE.setdefault("work", asyncio.Event()).set()
            await runtime.stop()

    asyncio.run(scenario())


def test_primary_worker_failure_preserves_global_failfast(tmp_path, fixtures):
    lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, main="run_crash"), data_dir=tmp_path / "data"
        )
        await runtime.start()
        await runtime.wait_failure()
        assert not runtime.ready
        await runtime.stop()
        assert not runtime.cleanup_pending

    asyncio.run(scenario())


def test_open_configuration_error_is_global_and_not_disguised_as_optional_storage(
    tmp_path, fixtures, monkeypatch
):
    from serafima_plugin_api import ConfigError

    lc = lifecycle_module()
    original = lc.LifecyclePlugin.open

    async def opening(plugin):
        if plugin.env.instance_id == "work":
            raise ConfigError("Confirmed foreign scope")
        await original(plugin)

    monkeypatch.setattr(lc.LifecyclePlugin, "open", opening)

    async def scenario():
        runtime = Runtime(profile=profile(tmp_path), data_dir=tmp_path / "data")
        with pytest.raises(ConfigError, match="foreign scope"):
            await runtime.start()
        assert not runtime.ready
        assert runtime.snapshot is None
        with pytest.raises(ServiceError):
            await runtime.invoke("main", CONTRACT, {})
        await runtime.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("isolated", [False, True])
def test_open_can_validate_loaded_metadata_without_publishing_or_opening_admission(
    tmp_path, fixtures, monkeypatch, isolated
):
    lc = lifecycle_module()
    observed = []
    original = lc.LifecyclePlugin.open

    async def opening(plugin):
        snapshot = plugin.env.composition().to_json()
        observed.append(snapshot["instances"])
        assert runtime.snapshot is None
        assert not runtime.ready
        with pytest.raises(ServiceError) as caught:
            await runtime.invoke("main", CONTRACT, {})
        assert caught.value.code == "not_ready"
        await original(plugin)

    monkeypatch.setattr(lc.LifecyclePlugin, "open", opening)
    selected = profile(tmp_path)
    if not isolated:
        selected = replace(selected, failure_areas=None)
    runtime = Runtime(profile=selected, data_dir=tmp_path / "data")

    async def scenario():
        await runtime.start()
        assert len(observed) == 2
        assert observed[0] == observed[1] == runtime.snapshot.to_json()["instances"]
        await runtime.stop()

    asyncio.run(scenario())


def test_failed_owned_spawn_disables_its_area_without_stopping_main(tmp_path, fixtures):
    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, work="spawn_crash"), data_dir=tmp_path / "data"
        )
        await runtime.start()
        try:
            assert await runtime.invoke("work", CONTRACT, {}) == {"spawned": True}
            await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert runtime.ready and runtime.fatal_cause is None
            assert (await runtime.invoke("main", CONTRACT, {}))["instance"] == "main"
            assert lc.STATE["work"]["close"] == 1
        finally:
            await runtime.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("behavior", ["close_uncooperative", "close_fail"])
def test_area_close_retains_original_attempt_and_never_admits_new_spawn(
    tmp_path, fixtures, behavior
):
    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, work=behavior), data_dir=tmp_path / "data"
        )
        await runtime.start()
        work = runtime._registry.get("work").plugin
        next(
            task for task in runtime._run_tasks if runtime._task_owners[task] == "work"
        ).cancel()
        try:
            await until(lambda: lc.STATE["work"]["close"] == 1)
            await asyncio.sleep(0.03)
            assert instance(runtime, "work")["cleanup"] == (
                "pending" if behavior == "close_uncooperative" else "failed"
            )
            assert (await runtime.invoke("main", CONTRACT, {}))["instance"] == "main"
            with pytest.raises(ServiceError) as caught:
                work.env.spawn(asyncio.sleep(0))
            assert caught.value.code == "area_unavailable"
            if behavior == "close_uncooperative":
                lc.CLOSE_RELEASE["work"].set()
                await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert lc.STATE["work"]["close"] == 1
        finally:
            lc.CLOSE_RELEASE.setdefault("work", asyncio.Event()).set()
            await runtime.stop()
        assert lc.STATE["work"]["close"] == 1

    asyncio.run(scenario())


def test_area_event_trace_failure_remains_global_fatal(tmp_path, fixtures, monkeypatch):
    from application.runtime.ports import TraceWriteError
    from infrastructure.runtime.trace import TraceStore

    lifecycle_module()
    original = TraceStore.emit_event

    def writing(self, epoch, instance_id, call_id, kind, payload):
        if kind == "runtime.area.unavailable":
            raise TraceWriteError("Synthetic availability event failure")
        return original(self, epoch, instance_id, call_id, kind, payload)

    monkeypatch.setattr(TraceStore, "emit_event", writing)

    async def scenario():
        runtime = Runtime(profile=profile(tmp_path), data_dir=tmp_path / "data")
        await runtime.start()
        next(
            task for task in runtime._run_tasks if runtime._task_owners[task] == "work"
        ).cancel()
        await runtime.wait_failure()
        assert not runtime.ready
        await runtime.stop()
        assert not runtime.cleanup_pending

    asyncio.run(scenario())


def test_same_main_caller_retains_unrelated_root_and_cached_refs_cannot_bypass_area(
    tmp_path, fixtures
):
    from serafima_plugin_api import ServiceRef

    lc = lifecycle_module()

    async def scenario():
        runtime = Runtime(
            profile=profile(tmp_path, work="wait_release"), data_dir=tmp_path / "data"
        )
        await runtime.start()
        main = runtime._registry.get("main")
        entered = asyncio.Event()
        release = asyncio.Event()

        async def route(payload, context):
            if payload.get("dependent"):
                return await main.plugin.env.call("dep", {}, context)
            entered.set()
            await release.wait()
            for operation in (
                lambda: main.plugin.env.call("dep", {}, context),
                lambda: main.plugin.env.call_ref(cached, {}, context),
            ):
                with pytest.raises(ServiceError) as caught:
                    await operation()
                assert caught.value.code == "area_unavailable"
            return {"unrelated": True}

        main.provides[CONTRACT] = route
        cached = ServiceRef("work", CONTRACT, runtime.epoch, runtime.snapshot.revision)
        dependent = asyncio.create_task(
            runtime.invoke("main", CONTRACT, {"dependent": True})
        )
        unrelated = asyncio.create_task(runtime.invoke("main", CONTRACT, {}))
        try:
            await entered.wait()
            await until(lambda: lc.STATE["work"]["calls"] == 1)
            next(
                task
                for task in runtime._run_tasks
                if runtime._task_owners[task] == "work"
            ).cancel()
            with pytest.raises(asyncio.CancelledError):
                await dependent
            await until(lambda: instance(runtime, "work")["cleanup"] == "complete")
            assert runtime.ready and not unrelated.done()
            for operation in (
                lambda: main.plugin.env.call("dep", {}),
                lambda: main.plugin.env.call_ref(cached, {}),
            ):
                with pytest.raises(ServiceError) as caught:
                    await operation()
                assert caught.value.code == "area_unavailable"
            assert lc.STATE["work"]["calls"] == 1
            release.set()
            assert await unrelated == {"unrelated": True}
        finally:
            release.set()
            await runtime.stop()
            await asyncio.gather(dependent, unrelated, return_exceptions=True)

    asyncio.run(scenario())
