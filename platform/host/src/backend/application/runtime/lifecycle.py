from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from serafima_plugin_api import ConfigError


class RuntimeState(StrEnum):
    NEW = "new"
    LOADING = "loading"
    READY = "ready"
    STARTING = "starting"
    RUNNING = "running"
    DRAINING = "draining"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


_TRANSITIONS = {
    RuntimeState.NEW: {RuntimeState.LOADING},
    RuntimeState.LOADING: {RuntimeState.READY, RuntimeState.FAILED},
    RuntimeState.READY: {
        RuntimeState.STARTING,
        RuntimeState.DRAINING,
        RuntimeState.FAILED,
    },
    RuntimeState.STARTING: {
        RuntimeState.RUNNING,
        RuntimeState.DRAINING,
        RuntimeState.FAILED,
    },
    RuntimeState.RUNNING: {RuntimeState.DRAINING, RuntimeState.FAILED},
    RuntimeState.DRAINING: {RuntimeState.STOPPING, RuntimeState.FAILED},
    RuntimeState.STOPPING: {RuntimeState.STOPPED, RuntimeState.FAILED},
    RuntimeState.STOPPED: set(),
    RuntimeState.FAILED: set(),
}

_ADMISSION_CLOSED = {
    RuntimeState.DRAINING,
    RuntimeState.STOPPING,
    RuntimeState.STOPPED,
    RuntimeState.FAILED,
}


def admission_error(state: RuntimeState, has_live_parent: bool) -> str | None:

    if has_live_parent or state is RuntimeState.RUNNING:
        return None
    if state in _ADMISSION_CLOSED:
        return "runtime_stopping"
    return "not_ready"


class Lifecycle:

    def __init__(self, on_change: Callable[[], None] | None = None) -> None:
        self._state = RuntimeState.NEW
        self._fatal_cause: str | None = None
        self._ready = False
        self._on_change = on_change

    @property
    def state(self) -> RuntimeState:
        return self._state

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def fatal_cause(self) -> str | None:
        return self._fatal_cause

    def enter(self, state: RuntimeState) -> None:
        if state not in _TRANSITIONS[self._state]:
            raise ConfigError(f"недопустимый переход {self._state} -> {state}")
        self._state = state
        if state is RuntimeState.READY:
            self._ready = True
        elif state is RuntimeState.DRAINING:
            self._ready = False
        if self._on_change is not None:
            self._on_change()

    def fail(self, cause: str) -> None:
        if self._state in (RuntimeState.STOPPED, RuntimeState.FAILED):
            return
        if self._fatal_cause is None:
            self._fatal_cause = cause
        self._ready = False
        self._state = RuntimeState.FAILED
        if self._on_change is not None:
            self._on_change()
