from __future__ import annotations

import asyncio
import importlib.metadata
import platform
import uuid
from collections.abc import Coroutine, Iterable, Mapping
from pathlib import Path
from typing import Any, TypeVar

from serafima_plugin_api import (
    AvailabilitySnapshot,
    CallContext,
    CompositionSnapshot,
    ConfigError,
    JsonObject,
    PackageIdentity,
    ServiceError,
    ServiceRef,
    canonical_json,
    json_copy,
)

from application.runtime import composition as composition_build
from application.runtime.areas import AreaSupervisor
from application.runtime.lifecycle import (
    Lifecycle,
    RuntimeState,
    admission_error,
)
from application.runtime.ports import RuntimeComponents, TraceWriteError, TraceWriter
from domain.runtime.instance import LoadedInstance
from domain.runtime.invocation import CallRecord
from domain.runtime.profile import PluginSpec, Profile
from domain.runtime.status import CallState

HOST_VERSION = "0.1.1"

T = TypeVar("T")


def _admission_message(error: str, state: RuntimeState) -> str:
    if error == "runtime_stopping":
        return f"runtime останавливается или остановлен: {state}"
    return f"runtime не готов принимать вызовы: {state}"


class RuntimeEnv:
    def __init__(
        self,
        runtime: RuntimeEngine,
        instance_id: str,
        state_dir: Path,
        artifact: PackageIdentity,
        bindings: Mapping[str, str] | None = None,
    ) -> None:
        self._runtime = runtime
        self.instance_id = instance_id
        self.state_dir = state_dir
        self.artifact = artifact
        self._bindings = frozenset(bindings) if bindings is not None else None

    def has_binding(self, alias: str) -> bool:
        if self._bindings is not None:
            return alias in self._bindings
        instance = self._runtime._registry.get(self.instance_id)
        if instance is None:
            return False
        return alias in instance.bindings

    @property
    def bound_aliases(self) -> frozenset[str]:
        if self._bindings is not None:
            return self._bindings
        instance = self._runtime._registry.get(self.instance_id)
        if instance is None:
            return frozenset()
        return frozenset(instance.bindings)

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        instance = self._runtime._registry.get(self.instance_id)
        if instance is None:
            raise ServiceError(
                "unavailable", f"экземпляр не найден: {self.instance_id}", {}
            )
        contract = instance.requires.get(alias) or instance.optional_requires.get(alias)
        if contract is None:
            raise ServiceError(
                "unsupported", f"alias не объявлен в requires: {alias}", {}
            )
        if alias not in instance.bindings:
            raise ServiceError(
                "unavailable", f"необязательный alias не привязан: {alias}", {}
            )
        return await self._runtime._dispatch(
            caller_instance=self.instance_id,
            provider_instance=instance.bindings[alias],
            contract=contract,
            payload=payload,
            context=context,
        )

    async def call_ref(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._runtime.call_ref(
            ref, payload, context, caller_instance=self.instance_id
        )

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        await self._runtime.emit(self.instance_id, kind, payload, context)

    def spawn(self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        error = admission_error(self._runtime.state, False)
        if error is not None:
            raise ServiceError(
                error, _admission_message(error, self._runtime.state), {}
            )
        if self._runtime._areas is not None:
            try:
                self._runtime._areas.admitted(self.instance_id)
            except BaseException:
                coroutine.close()
                raise
        task = asyncio.create_task(coroutine)
        self._runtime._track_background(task, self.instance_id)
        return task

    def composition(self) -> CompositionSnapshot:
        snapshot = self._runtime._snapshot or self._runtime._loading_snapshot
        if snapshot is None:
            raise ServiceError("not_ready", "состав ещё не опубликован", {})
        return snapshot

    def availability(self) -> AvailabilitySnapshot:
        return self._runtime.availability()


class RuntimeEngine:
    def __init__(
        self,
        *,
        profile: Profile,
        data_dir: Path,
        components: RuntimeComponents,
    ) -> None:
        self._profile = profile
        self._data_dir = Path(data_dir)
        self._components = components
        self._lock = components.lock
        self._lock_acquired = False
        self._trace: TraceWriter | None = None
        self._registry = components.registry
        self._snapshot: CompositionSnapshot | None = None
        self._loading_snapshot: CompositionSnapshot | None = None
        self._epoch = ""
        self._epoch_active = False
        self._closed = False
        self._ready_or_stopped = asyncio.Event()
        self._failed_or_stopped = asyncio.Event()
        self._lifecycle = Lifecycle(on_change=self._on_lifecycle_change)
        self._supervisor = components.supervisor
        self._running: dict[str, str] = {}
        self._call_tasks: dict[str, asyncio.Task] = {}
        self._background: set[asyncio.Task] = set()
        self._run_tasks: set[asyncio.Task] = set()
        self._cancel_requested: set[str] = set()
        self._cancel_requested_tasks: set[asyncio.Task] = set()
        self._calls_idle = asyncio.Event()
        self._calls_idle.set()
        self._shutdown_task: asyncio.Task | None = None
        self._startup_task: asyncio.Task | None = None
        self._startup_unwinding = False
        self._startup_error: BaseException | None = None
        self._startup_failure = asyncio.Event()
        self._cleanup_complete = asyncio.Event()
        self._cleanup_interrupted = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._opened_instances: list[LoadedInstance] = []
        self._closed_instances: set[str] = set()
        self._deferred: set[asyncio.Task] = set()
        self._availability_material: str | None = None
        self._availability_revision = 0
        self._availability_close_failed = False
        self._close_lock = asyncio.Lock()
        self._task_owners: dict[asyncio.Task, str] = {}
        self._areas = (
            AreaSupervisor(self, profile.failure_areas)
            if profile.failure_areas is not None
            else None
        )

    def availability(self) -> AvailabilitySnapshot:
        if not self._epoch:
            raise ServiceError("not_ready", "Состояние runtime ещё недоступно", {})
        active = self.state in (
            RuntimeState.READY,
            RuntimeState.STARTING,
            RuntimeState.RUNNING,
        )
        if active:
            status = "available"
        elif self.state in (RuntimeState.NEW, RuntimeState.LOADING):
            status = "starting"
        else:
            status = "unavailable"
        cleanup = "not_required"
        if status == "unavailable":
            if self._availability_close_failed or self._cleanup_interrupted:
                cleanup = "failed"
            elif self._closed:
                cleanup = "complete"
            else:
                cleanup = "pending"
        observation: JsonObject = {
            "status": status,
            "cleanup": cleanup,
            "cause": None,
        }
        payload: JsonObject = {
            "host_epoch": self._epoch,
            "primary_area_id": "runtime",
            "ready": self.ready and active,
            "areas": [{"area_id": "runtime", **observation}],
            "instances": [
                {"instance_id": spec.id, "area_id": "runtime", **observation}
                for spec in self._profile.plugins
            ],
        }
        if self._areas is not None:
            payload = self._areas.payload()
        material = canonical_json(payload)
        if material != self._availability_material:
            self._availability_revision += 1
            self._availability_material = material
        payload["resource_revision"] = f"ra{self._availability_revision}"
        return AvailabilitySnapshot(payload)

    @property
    def epoch(self) -> str:
        return self._epoch

    @property
    def state(self) -> RuntimeState:
        return self._lifecycle.state

    @property
    def ready(self) -> bool:
        return self._lifecycle.ready

    @property
    def fatal_cause(self) -> str | None:
        return self._lifecycle.fatal_cause

    @property
    def startup_error(self) -> BaseException | None:
        return self._startup_error

    @property
    def cleanup_pending(self) -> bool:
        startup = self._startup_task
        return (
            self._startup_error is not None
            or (self._shutdown_task is not None and not self._closed)
        ) and (
            self._lock_acquired
            or self._trace is not None
            or (startup is not None and not startup.done())
        )

    @property
    def cleanup_phase(self) -> str:
        return "startup" if self._startup_error is not None else "shutdown"

    @property
    def cleanup_cause(self) -> BaseException:
        return self._startup_error or RuntimeError(
            self.fatal_cause or "shutdown_cleanup_pending"
        )

    async def drain_startup_cleanup(self, seconds: float) -> bool:
        if not self.cleanup_pending:
            return True
        self._check_cleanup_loop()
        if self._cleanup_interrupted:
            return False
        try:
            await asyncio.wait_for(self._cleanup_complete.wait(), seconds)
        except TimeoutError:
            return False
        return not self.cleanup_pending

    def _check_cleanup_loop(self) -> None:
        if self.cleanup_pending and self._loop is not asyncio.get_running_loop():
            raise RuntimeError("cleanup_pending: требуется исходный event loop")

    @property
    def snapshot(self) -> CompositionSnapshot | None:
        return self._snapshot

    def _on_lifecycle_change(self) -> None:
        if self._lifecycle.ready or self._lifecycle.fatal_cause is not None:
            self._ready_or_stopped.set()
        if self._lifecycle.fatal_cause is not None:
            self._failed_or_stopped.set()

    async def wait_failure(self) -> str | None:
        while self._lifecycle.fatal_cause is None and self._trace is not None:
            await self._failed_or_stopped.wait()
        return self._lifecycle.fatal_cause

    async def wait_ready(self) -> None:
        while not self._lifecycle.ready:
            cause = self._lifecycle.fatal_cause
            if cause is not None or self._trace is None:
                raise RuntimeError(f"runtime не достиг ready: {cause or 'остановлен'}")
            await self._ready_or_stopped.wait()

    async def start(self) -> None:
        if self._lifecycle.state is not RuntimeState.NEW:
            raise ConfigError("runtime уже запущен")
        self._lifecycle.enter(RuntimeState.LOADING)
        self._loop = asyncio.get_running_loop()
        task = asyncio.create_task(self._start())
        self._startup_task = task
        task.add_done_callback(self._on_startup_done)
        failure = asyncio.create_task(self._startup_failure.wait())
        try:
            await asyncio.wait({task, failure}, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                await task
            elif self._startup_error is not None:
                raise self._startup_error
        except BaseException as exc:
            self._fail_startup(exc)
            try:
                await self.stop()
            except asyncio.CancelledError:
                pass
            if self.cleanup_pending:
                exc.add_note(
                    "cleanup_pending: требуется завершить cleanup в исходном loop"
                )
            raise
        finally:
            failure.cancel()
            await asyncio.gather(failure, return_exceptions=True)

    def _fail_startup(self, exc: BaseException) -> None:
        if self._startup_error is None:
            self._startup_error = exc
        self._lifecycle.fail(f"start не удался: {str(exc) or type(exc).__name__}")
        self._snapshot = None
        self._loading_snapshot = None
        self._startup_failure.set()

    def _on_startup_done(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()

    async def _start(self) -> None:
        self._startup_task = asyncio.current_task()
        try:
            self._lock.acquire()
            self._lock_acquired = True
            trace = self._components.open_trace()
            self._trace = trace
            trace.recover_interrupted()
            self._epoch = str(uuid.uuid4())
            loaded = self._components.load_instances(self._create_env)
            self._registry.install(loaded)
            trace.begin_epoch(
                self._epoch,
                python_version=platform.python_version(),
                host_version=HOST_VERSION,
                api_version=_api_version(),
                sdk_version=None,
                code_digests=canonical_json(
                    {
                        instance.instance_id: instance.artifact.code_sha256
                        for instance in loaded
                    }
                ),
                profile=canonical_json(self._profile.to_json()),
            )
            self._epoch_active = True
            self._loading_snapshot = composition_build.build_snapshot(
                self._epoch,
                composition_build.compute_revision(self._profile, loaded),
                loaded,
            )
            for instance in loaded:
                if self._areas is None:
                    await instance.plugin.open()
                    self._opened_instances.append(instance)
                else:
                    name = instance.instance_id
                    if self._areas.states[name]["status"] == "unavailable":
                        continue
                    self._opened_instances.append(instance)
                    try:
                        await instance.plugin.open()
                    except ConfigError:
                        raise
                    except Exception:
                        self._areas.fail(name, "startup_failed")
                        if self._lifecycle.fatal_cause is not None:
                            raise
                    else:
                        self._areas.opened(name)
                if self._lifecycle.fatal_cause is not None:
                    raise RuntimeError(self._lifecycle.fatal_cause)
            snapshot = self._loading_snapshot
            assert snapshot is not None
            trace.set_snapshot(self._epoch, canonical_json(snapshot.to_json()))
            self._snapshot = snapshot
            self._loading_snapshot = None
            self._lifecycle.enter(RuntimeState.READY)
            self._start_run_tasks(loaded)
            self._lifecycle.enter(RuntimeState.STARTING)
            self._lifecycle.enter(RuntimeState.RUNNING)
        except BaseException as exc:
            self._fail_startup(exc)
            if self._lock_acquired and self._trace is None:
                self._finalize([])
            raise

    async def stop(self) -> None:
        self._check_cleanup_loop()
        startup = self._startup_task
        if self._trace is None and (startup is None or startup.done()):
            return
        task = self._shutdown_task
        if task is None or task.done():
            task = asyncio.create_task(self._shutdown())
            self._shutdown_task = task
        await asyncio.shield(task)

    async def open(self) -> None:
        await self.start()

    async def close(self) -> None:
        await self.stop()

    def _start_run_tasks(self, loaded: list[LoadedInstance]) -> None:
        for instance in loaded:
            if self._areas is not None and not self._areas.available(
                instance.instance_id
            ):
                continue
            run = getattr(instance.plugin, "run", None)
            if run is None:
                continue
            task = asyncio.create_task(run())
            self._run_tasks.add(task)
            self._track_background(task, instance.instance_id)

    async def _shutdown(self) -> None:
        lifecycle = self._lifecycle
        startup = self._startup_task
        if startup is not None and not startup.done():
            self._fail_startup(asyncio.CancelledError("start остановлен до завершения"))
            if self._startup_unwinding:
                unfinished = await self._supervisor.wait_tasks([startup])
            elif startup not in self._cancel_requested_tasks:
                self._cancel_requested_tasks.add(startup)
                unfinished = await self._supervisor.cancel_tasks([startup])
            else:
                unfinished = {startup}
            if unfinished:
                self._defer("start не завершился в cancel_seconds", unfinished)
                return
        if lifecycle.fatal_cause is None and lifecycle.state in (
            RuntimeState.READY,
            RuntimeState.STARTING,
            RuntimeState.RUNNING,
        ):
            lifecycle.enter(RuntimeState.DRAINING)
            await self._supervisor.wait_grace(self._calls_idle)
        if lifecycle.fatal_cause is None and lifecycle.state is RuntimeState.DRAINING:
            lifecycle.enter(RuntimeState.STOPPING)
        if self._areas is not None:
            unfinished = await self._areas.stop()
            if unfinished:
                self._defer("cleanup области ещё не завершён", unfinished)
                return
        unfinished = await self._cancel_active()
        if unfinished:
            self._defer("задачи не завершились в cancel_seconds", unfinished)
            return
        async with self._close_lock:
            errors, deferred = await self._supervisor.close_instances(
                self._opened_instances,
                self._closed_instances,
                retain_errors=self._areas is not None,
            )
        if deferred:
            self._defer(
                "close превысил close_seconds: "
                + ", ".join(item["instance"].instance_id for item in deferred),
                [],
                deferred,
            )
            return
        if errors and self._areas is not None:
            self._availability_close_failed = True
            self._cleanup_interrupted = True
            self._lifecycle.fail("shutdown_failed: " + "; ".join(errors))
            return
        self._finalize(errors)

    async def _cancel_active(self) -> set[asyncio.Task]:
        fresh: list[asyncio.Task] = []
        for call_id, task in self._call_tasks.items():
            if task not in self._cancel_requested_tasks:
                self._cancel_requested_tasks.add(task)
                self._cancel_requested.add(call_id)
                fresh.append(task)
        for task in self._background:
            if task not in self._cancel_requested_tasks:
                self._cancel_requested_tasks.add(task)
                fresh.append(task)
        unfinished = await self._supervisor.cancel_tasks(fresh)
        still_running = {task for task in self._tracked_tasks() if not task.done()}
        return unfinished | still_running

    def _defer(
        self,
        cause: str,
        tasks: Iterable[asyncio.Task],
        close_items: Iterable[dict] = (),
    ) -> None:
        tracked = set(tasks)
        tracked.update(item["task"] for item in close_items)
        if self._lifecycle.fatal_cause is None:
            self._lifecycle.fail(f"shutdown_failed: {cause}")
        self._deferred = tracked
        for task in tracked:
            task.add_done_callback(self._on_deferred_done)

    def _on_deferred_done(self, task: asyncio.Task) -> None:
        self._deferred.discard(task)
        if (
            self._startup_error is not None
            and task.cancelled()
            and task not in self._cancel_requested_tasks
        ):
            self._cleanup_interrupted = True
            return
        if self._deferred or self._trace is None:
            return
        if self._cleanup_interrupted or task.get_loop().is_closed():
            return
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = task.get_loop().create_task(self._shutdown())
            self._shutdown_task.add_done_callback(self._on_shutdown_done)

    def _finalize(self, close_errors: list[str]) -> None:
        self._availability_close_failed = bool(close_errors)
        trace = self._trace
        fatal = self._lifecycle.fatal_cause or ("; ".join(close_errors) or None)
        if trace is not None:
            if self._epoch_active:
                try:
                    trace.finish_epoch(self._epoch, fatal_cause=fatal)
                except Exception as exc:
                    fatal = fatal or f"не удалось записать остановку epoch: {exc}"
            try:
                trace.close()
            except Exception:
                pass
        self._trace = None
        self._snapshot = None
        self._loading_snapshot = None
        self._epoch_active = False
        self._closed = True
        self._running.clear()
        self._call_tasks.clear()
        self._cancel_requested.clear()
        self._cancel_requested_tasks.clear()
        if self._lock_acquired:
            self._lock.release()
            self._lock_acquired = False
        self._cleanup_complete.set()
        self._ready_or_stopped.set()
        self._failed_or_stopped.set()
        if fatal is not None:
            self._lifecycle.fail(fatal)
        else:
            self._lifecycle.enter(RuntimeState.STOPPED)

    def _on_shutdown_done(self, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self._lifecycle.fail(f"shutdown_failed: {exc}")

    def _is_noncritical_background(self) -> bool:
        if self._areas is None:
            return False
        current = asyncio.current_task()
        if current is None or current not in self._background:
            return False
        owner = self._task_owners.get(current)
        if owner is None:
            return False
        area_id = self._areas.owners.get(owner)
        if area_id is None:
            return False
        area = self._areas.areas[area_id]
        return not (
            area.area_id == self._areas.policy.primary_area_id
            and owner in area.critical_instance_ids
        )

    def _fatal(self, cause: str, error: BaseException | None = None) -> None:
        active = self._trace is not None
        self._lifecycle.fail(cause)
        if asyncio.current_task() is self._startup_task:
            self._startup_unwinding = True
            self._fail_startup(error or RuntimeError(cause))
        if active and self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(self._shutdown())
            self._shutdown_task.add_done_callback(self._on_shutdown_done)

    def _track_background(self, task: asyncio.Task, owner: str | None = None) -> None:
        self._background.add(task)
        if owner is not None:
            self._task_owners[task] = owner
        task.add_done_callback(self._on_background_done)

    def _on_background_done(self, task: asyncio.Task) -> None:
        self._background.discard(task)
        was_run = task in self._run_tasks
        self._run_tasks.discard(task)
        owner = self._task_owners.pop(task, None)
        if (
            self._areas is not None
            and owner is not None
            and self.state is RuntimeState.RUNNING
        ):
            if task.cancelled():
                if was_run and not (
                    task in self._cancel_requested_tasks
                    and self._areas.states[owner]["status"] == "unavailable"
                ):
                    self._areas.fail(owner, "worker_cancelled")
            elif task.exception() is not None:
                self._areas.fail(owner, "worker_failed")
            elif was_run:
                self._areas.fail(owner, "worker_ended")
            return
        if was_run and self._lifecycle.state is RuntimeState.RUNNING:
            if task.cancelled():
                self._fatal("run отменён вне остановки runtime")
                return
            exc = task.exception()
            if exc is not None:
                self._fatal(f"фоновая задача завершилась ошибкой: {exc}")
                return
            self._fatal("run завершился до остановки runtime")
            return
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            self._fatal(f"фоновая задача завершилась ошибкой: {exc}")

    def _tracked_tasks(self) -> list[asyncio.Task]:
        return list(self._call_tasks.values()) + list(self._background)

    async def invoke(
        self,
        instance_id: str,
        contract: str,
        payload: JsonObject,
        context: CallContext | None = None,
    ) -> JsonObject:
        return await self._dispatch(
            caller_instance=None,
            provider_instance=instance_id,
            contract=contract,
            payload=payload,
            context=context,
        )

    async def invoke_root(
        self,
        instance_id: str,
        contract: str,
        payload: JsonObject,
    ) -> tuple[str | None, str | None, JsonObject | None, JsonObject | None]:
        ids: dict[str, str] = {}
        try:
            result = await self._dispatch(
                caller_instance=None,
                provider_instance=instance_id,
                contract=contract,
                payload=payload,
                context=None,
                ids=ids,
            )
        except ServiceError as exc:
            return (
                ids.get("run_id"),
                ids.get("call_id"),
                None,
                {"code": exc.code, "message": exc.message},
            )
        return ids.get("run_id"), ids.get("call_id"), result, None

    async def call_ref(
        self,
        ref: ServiceRef,
        payload: JsonObject,
        context: CallContext | None = None,
        *,
        caller_instance: str | None = None,
    ) -> JsonObject:
        trace = self._trace
        error = admission_error(self._lifecycle.state, context is not None)
        if error is None and trace is None:
            error = "not_ready"
        if error is not None:
            raise ServiceError(
                error, _admission_message(error, self._lifecycle.state), {}
            )
        if ref.host_epoch != self._epoch:
            raise ServiceError(
                "stale_host_epoch", f"epoch ссылки не совпал: {ref.host_epoch}", {}
            )
        if trace is None or self._snapshot is None:
            raise ServiceError("not_ready", "runtime не готов принимать вызовы", {})
        if ref.catalog_revision != self._snapshot.revision:
            raise ServiceError(
                "stale_catalog_revision",
                f"revision ссылки не совпал: {ref.catalog_revision}",
                {},
            )
        return await self._dispatch(
            caller_instance=caller_instance,
            provider_instance=ref.instance_id,
            contract=ref.contract,
            payload=payload,
            context=context,
        )

    async def emit(
        self,
        instance_id: str,
        kind: str,
        payload: JsonObject,
        context: CallContext | None = None,
    ) -> None:
        trace = self._trace
        if trace is None or not self._epoch_active:
            raise ServiceError("not_ready", "runtime не готов писать события", {})
        if not isinstance(kind, str) or not kind:
            raise ServiceError(
                "bad_request", "kind события должен быть непустой строкой", {}
            )
        parent = self._check_context(context, instance_id)
        try:
            canonical_payload = canonical_json(payload)
        except ValueError as exc:
            raise ServiceError(
                "bad_request", f"payload события не является JSON: {exc}", {}
            ) from exc
        try:
            trace.emit_event(
                self._epoch,
                instance_id,
                parent.call_id if parent is not None else None,
                kind,
                canonical_payload,
            )
        except TraceWriteError as exc:
            if not self._is_noncritical_background():
                self._fatal(f"не удалось записать событие: {exc}", exc)
            raise

    async def _dispatch(
        self,
        *,
        caller_instance: str | None,
        provider_instance: str,
        contract: str,
        payload: JsonObject,
        context: CallContext | None,
        ids: dict[str, str] | None = None,
    ) -> JsonObject:
        trace = self._trace
        error = admission_error(self._lifecycle.state, context is not None)
        if error is not None:
            raise ServiceError(
                error, _admission_message(error, self._lifecycle.state), {}
            )
        if trace is None:
            raise ServiceError(
                "not_ready", _admission_message("not_ready", self._lifecycle.state), {}
            )
        instance = self._registry.get(provider_instance)
        if instance is None:
            raise ServiceError(
                "unavailable", f"экземпляр не найден: {provider_instance}", {}
            )
        if self._areas is not None:
            self._areas.admitted(provider_instance)
            if caller_instance is not None:
                self._areas.admitted(caller_instance)
        handler = instance.provides.get(contract)
        if handler is None:
            raise ServiceError(
                "unsupported",
                f"контракт не опубликован {provider_instance}: {contract}",
                {},
            )
        parent = self._check_context(context, caller_instance)
        if (
            self._areas is not None
            and parent is not None
            and parent.call_id in self._cancel_requested
        ):
            raise ServiceError("cancelled", "Вызов отменён", {})
        stores_payloads = bool(getattr(trace, "stores_payloads", True))
        try:
            handler_input = json_copy(payload)
            canonical_input = (
                canonical_json(handler_input)
                if stores_payloads
                else '{"redacted":true}'
            )
        except ValueError as exc:
            raise ServiceError(
                "bad_request", f"вход не является JSON: {exc}", {}
            ) from exc
        call_id = str(uuid.uuid4())
        run_id = parent.run_id if parent is not None else str(uuid.uuid4())
        if ids is not None:
            ids["call_id"] = call_id
            ids["run_id"] = run_id
        record = CallRecord(
            call_id=call_id,
            run_id=run_id,
            parent_call_id=parent.call_id if parent is not None else None,
            epoch=self._epoch,
            caller_instance=caller_instance,
            provider_instance=provider_instance,
            contract=contract,
            input=canonical_input,
            started_at=trace.now(),
        )
        try:
            trace.start_call(
                record,
                canonical_json(
                    {
                        "call_id": call_id,
                        "run_id": run_id,
                        "contract": contract,
                        "provider": provider_instance,
                        "caller": caller_instance,
                    }
                ),
            )
        except TraceWriteError as exc:
            if not self._is_noncritical_background():
                self._fatal(f"не удалось записать начало вызова: {exc}")
            raise ServiceError(
                "failed", f"не удалось записать вызов в trace: {exc}", {}
            ) from exc
        self._running[call_id] = provider_instance
        task = asyncio.current_task()
        if task is not None:
            self._call_tasks[call_id] = task
        self._calls_idle.clear()
        try:
            return await self._execute(
                trace,
                call_id,
                handler,
                handler_input,
                parent,
                run_id,
                stores_payloads=stores_payloads,
            )
        except TraceWriteError as exc:
            raise ServiceError(
                "failed", f"не удалось записать вызов в trace: {exc}", {}
            ) from exc

    async def _execute(
        self,
        trace: TraceWriter,
        call_id: str,
        handler,
        handler_input: JsonObject,
        parent: CallContext | None,
        run_id: str,
        *,
        stores_payloads: bool,
    ) -> JsonObject:
        child_context = CallContext(
            run_id=run_id,
            call_id=call_id,
            parent_call_id=parent.call_id if parent is not None else None,
        )
        try:
            raw = await handler(handler_input, child_context)
        except ServiceError as exc:
            self._finish(trace, call_id, CallState.FAILED, error=_error_json(exc))
            raise
        except asyncio.CancelledError:
            try:
                self._finish(
                    trace,
                    call_id,
                    CallState.CANCELLED,
                    error=_error_json(ServiceError("cancelled", "вызов отменён", {})),
                )
            except TraceWriteError:
                pass
            finally:
                raise
        except BaseException as exc:
            wrapped = ServiceError(
                "failed",
                f"неожиданное исключение обработчика:" f" {type(exc).__name__}: {exc}",
                {"exception_type": type(exc).__name__},
            )
            self._finish(trace, call_id, CallState.FAILED, error=_error_json(wrapped))
            raise wrapped from exc
        try:
            result_copy = json_copy(raw)
            canonical_result = (
                canonical_json(result_copy) if stores_payloads else '{"redacted":true}'
            )
        except ValueError as exc:
            wrapped = ServiceError("failed", f"результат не является JSON: {exc}", {})
            self._finish(trace, call_id, CallState.FAILED, error=_error_json(wrapped))
            raise wrapped
        if call_id in self._cancel_requested:
            try:
                self._finish(
                    trace,
                    call_id,
                    CallState.CANCELLED,
                    error=_error_json(ServiceError("cancelled", "вызов отменён", {})),
                )
            except TraceWriteError:
                pass
            raise asyncio.CancelledError
        self._finish(trace, call_id, CallState.SUCCEEDED, result=canonical_result)
        return result_copy

    def _finish(
        self,
        trace: TraceWriter,
        call_id: str,
        state: CallState,
        *,
        result: str | None = None,
        error: str | None = None,
    ) -> None:
        provider = self._running.pop(call_id, None)
        self._call_tasks.pop(call_id, None)
        if not self._call_tasks:
            self._calls_idle.set()
        try:
            trace.finish_call(
                call_id,
                str(state),
                canonical_json({"call_id": call_id, "state": str(state)}),
                result=result,
                error=error,
                epoch=self._epoch,
                provider_instance=provider,
            )
        except TraceWriteError as exc:
            if not self._is_noncritical_background():
                self._fatal(f"не удалось записать итог вызова: {exc}")
            raise

    def _check_context(
        self, context: CallContext | None, caller_instance: str | None
    ) -> CallContext | None:
        if context is None:
            return None
        provider = self._running.get(context.call_id)
        if provider is None or provider != caller_instance:
            raise ServiceError(
                "invalid_context",
                "context не принадлежит живому parent вызывающего экземпляра"
                " текущего epoch",
                {},
            )
        return context

    def _create_env(self, spec: PluginSpec, identity: PackageIdentity) -> RuntimeEnv:
        state_dir = self._data_dir / "state" / spec.id
        state_dir.mkdir(parents=True, exist_ok=True)
        return RuntimeEnv(self, spec.id, state_dir, identity, bindings=spec.bindings)


def _api_version() -> str | None:
    try:
        return importlib.metadata.version("serafima-plugin-api")
    except importlib.metadata.PackageNotFoundError:
        return None


def _error_json(exc: ServiceError) -> str:
    return canonical_json(
        {"code": exc.code, "message": exc.message, "details": exc.details}
    )
