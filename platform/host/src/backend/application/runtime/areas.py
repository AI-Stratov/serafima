"""Explicit failure areas with retained task and close ownership."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import JsonObject, ServiceError, canonical_json

from application.runtime.lifecycle import RuntimeState
from application.runtime.ports import TraceWriteError
from domain.runtime.profile import FailureAreas

if TYPE_CHECKING:
    from application.runtime.invoke import RuntimeEngine


class AreaSupervisor:
    def __init__(self, runtime: RuntimeEngine, policy: FailureAreas) -> None:
        self.runtime = runtime
        self.policy = policy
        self.areas = {area.area_id: area for area in policy.areas}
        self.owners = {
            name: area.area_id for area in policy.areas for name in area.instance_ids
        }
        self.states: dict[str, JsonObject] = {
            name: {"status": "starting", "cleanup": "not_required", "cause": None}
            for name in self.owners
        }
        self.controls: dict[str, asyncio.Task] = {}
        self.pending: dict[str, set[asyncio.Task]] = {}
        self.closing = False

    def available(self, name: str) -> bool:
        return self.states[name]["status"] == "available"

    def admitted(self, name: str) -> None:
        if self.closing:
            raise ServiceError("runtime_stopping", "Runtime останавливается", {})
        state = self.states[name]
        if state["status"] == "unavailable":
            area = self.owners[name]
            critical = name in self.areas[area].critical_instance_ids
            raise ServiceError(
                "area_unavailable" if critical else "instance_unavailable",
                "Возможность временно недоступна",
                {"area_id": area, "instance_id": name},
            )

    def opened(self, name: str) -> None:
        if self.states[name]["status"] == "starting":
            self.states[name]["status"] = "available"

    def fail(self, name: str, code: str) -> None:
        area = self.areas[self.owners[name]]
        critical = name in area.critical_instance_ids
        key = area.area_id if critical else "@" + name
        members = area.instance_ids if critical else (name,)
        cause: JsonObject = {"code": code, "instance_id": name}
        for member in members:
            if self.states[member]["status"] != "unavailable":
                self.states[member] = {
                    "status": "unavailable",
                    "cleanup": "pending",
                    "cause": cause,
                }
        trace = self.runtime._trace
        if trace is not None:
            try:
                trace.emit_event(
                    self.runtime.epoch,
                    name,
                    None,
                    "runtime.area.unavailable",
                    canonical_json(
                        {
                            "area_id": area.area_id,
                            "instance_ids": list(members),
                            "cause": cause,
                        }
                    ),
                )
            except TraceWriteError as exc:
                self.runtime._fatal("Не удалось сохранить состояние доступности", exc)
                return
        if critical and area.area_id == self.policy.primary_area_id:
            self.runtime._fatal(f"{code}: {name}")
            return
        self._schedule(key, members)

    def _schedule(self, key: str, members: tuple[str, ...]) -> None:
        if self.closing:
            return
        current = self.controls.get(key)
        if current is not None and not current.done():
            return
        task = asyncio.create_task(self._cleanup(key, members))
        self.controls[key] = task
        task.add_done_callback(self._control_done)

    def _control_done(self, task: asyncio.Task) -> None:
        if task.cancelled():
            if not self.closing:
                self.runtime._fatal("cleanup области отменён")
            return
        error = task.exception()
        if error is not None:
            self.runtime._fatal("cleanup области завершился ошибкой", error)

    async def _cleanup(self, key: str, members: tuple[str, ...]) -> None:
        runtime = self.runtime
        tasks = (
            self.pending.get(key, set())
            | {
                task
                for call_id, task in runtime._call_tasks.items()
                if runtime._running.get(call_id) in members
            }
            | {
                task
                for task in runtime._background
                if runtime._task_owners.get(task) in members
            }
        )
        current = asyncio.current_task()
        if current is not None:
            tasks.discard(current)
        tasks = {task for task in tasks if not task.done()}
        fresh = tasks - runtime._cancel_requested_tasks
        for call_id, task in runtime._call_tasks.items():
            if task in tasks:
                runtime._cancel_requested.add(call_id)
        runtime._cancel_requested_tasks.update(tasks)
        await runtime._supervisor.cancel_tasks(fresh)
        remaining = {task for task in tasks if not task.done()}
        self.pending[key] = remaining
        if remaining:
            for task in remaining:
                task.add_done_callback(lambda done: self._schedule(key, members))
            return
        instances = [
            item for item in runtime._opened_instances if item.instance_id in members
        ]
        async with runtime._close_lock:
            errors, deferred = await runtime._supervisor.close_instances(
                instances,
                runtime._closed_instances,
                retain_errors=True,
            )
        if deferred:
            for item in deferred:
                item["task"].add_done_callback(
                    lambda done: self._schedule(key, members)
                )
            return
        for member in members:
            self.states[member]["cleanup"] = "failed" if errors else "complete"
        if errors:
            for member in members:
                self.states[member]["cause"] = {
                    "code": "cleanup_failed",
                    "instance_id": member,
                }

    async def stop(self) -> set[asyncio.Task]:
        self.closing = True
        return await self.runtime._supervisor.wait_tasks(self.controls.values())

    def payload(self) -> JsonObject:
        runtime = self.runtime
        active = runtime.state in (
            RuntimeState.READY,
            RuntimeState.STARTING,
            RuntimeState.RUNNING,
        )
        instances: list[JsonObject] = []
        for name, row in self.states.items():
            state = dict(row)
            if not active and runtime.state not in (
                RuntimeState.NEW,
                RuntimeState.LOADING,
            ):
                state["status"] = "unavailable"
                if name in runtime._closed_instances:
                    state["cleanup"] = "complete"
                elif runtime._availability_close_failed or runtime._cleanup_interrupted:
                    state["cleanup"] = "failed"
                else:
                    state["cleanup"] = "pending"
            instances.append(
                {"instance_id": name, "area_id": self.owners[name], **state}
            )
        areas: list[JsonObject] = []
        for area in self.policy.areas:
            critical = [
                row
                for row in instances
                if row["instance_id"] in area.critical_instance_ids
            ]
            bad = next(
                (row for row in critical if row["status"] == "unavailable"), None
            )
            status = (
                "unavailable"
                if bad is not None
                else (
                    "available"
                    if all(row["status"] == "available" for row in critical)
                    else "starting"
                )
            )
            affected = [
                row
                for row in instances
                if row["area_id"] == area.area_id and row["status"] == "unavailable"
            ]
            cleanup = "not_required"
            if bad is not None:
                cleanup = (
                    "failed"
                    if any(row["cleanup"] == "failed" for row in affected)
                    else (
                        "pending"
                        if any(row["cleanup"] == "pending" for row in affected)
                        else "complete"
                    )
                )
            areas.append(
                {
                    "area_id": area.area_id,
                    "status": status,
                    "cleanup": cleanup,
                    "cause": bad["cause"] if bad is not None else None,
                }
            )
        primary = next(
            row for row in areas if row["area_id"] == self.policy.primary_area_id
        )
        return {
            "host_epoch": runtime.epoch,
            "primary_area_id": self.policy.primary_area_id,
            "ready": runtime.ready and primary["status"] == "available",
            "areas": cast(list, areas),
            "instances": cast(list, instances),
        }
