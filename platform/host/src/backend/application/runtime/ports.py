from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from serafima_plugin_api import PackageIdentity, PluginEnv

from application.runtime.registry import RuntimeRegistry
from application.runtime.supervisor import Supervisor
from domain.runtime.instance import LoadedInstance
from domain.runtime.invocation import CallRecord
from domain.runtime.profile import PluginSpec

EnvFactory = Callable[[PluginSpec, PackageIdentity], PluginEnv]


class TraceWriteError(RuntimeError):
    pass


class RuntimeLockPort(Protocol):
    def acquire(self) -> None: ...

    def release(self) -> None: ...


class TraceWriter(Protocol):
    @property
    def stores_payloads(self) -> bool: ...

    def now(self) -> str: ...

    def recover_interrupted(self) -> int: ...

    def begin_epoch(
        self,
        epoch: str,
        *,
        python_version: str,
        host_version: str,
        api_version: str | None,
        sdk_version: str | None,
        code_digests: str,
        profile: str,
    ) -> None: ...

    def finish_epoch(self, epoch: str, fatal_cause: str | None = None) -> None: ...

    def set_snapshot(self, epoch: str, snapshot: str) -> None: ...

    def start_call(self, record: CallRecord, event_payload: str) -> None: ...

    def finish_call(
        self,
        call_id: str,
        state: str,
        event_payload: str,
        *,
        result: str | None = None,
        error: str | None = None,
        epoch: str | None = None,
        provider_instance: str | None = None,
    ) -> None: ...

    def emit_event(
        self,
        epoch: str,
        instance: str | None,
        call_id: str | None,
        kind: str,
        payload: str,
    ) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class RuntimeComponents:
    lock: RuntimeLockPort
    registry: RuntimeRegistry
    supervisor: Supervisor
    open_trace: Callable[[], TraceWriter]
    load_instances: Callable[[EnvFactory], list[LoadedInstance]]
