from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Coroutine, Literal, Mapping, Protocol, TypeVar

from .composition import CompositionSnapshot
from .availability import AvailabilitySnapshot
from .contributions import Contribution, PackageIdentity, ServiceRef
from .context import CallContext, JsonObject

T = TypeVar("T")


class Handler(Protocol):
    async def __call__(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject: ...


class Factory(Protocol):
    def __call__(self, config: JsonObject, env: PluginEnv) -> Plugin: ...


class Plugin(Protocol):
    api_version: Literal["0.1"]
    plugin_id: str
    provides: Mapping[str, Handler]
    requires: Mapping[str, str]
    contributions: tuple[Contribution, ...]

    async def open(self) -> None: ...

    async def close(self) -> None: ...


class PluginEnv(Protocol):
    instance_id: str
    state_dir: Path
    artifact: PackageIdentity

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject: ...

    async def call_ref(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject: ...

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None: ...

    def spawn(self, coroutine: Coroutine[Any, Any, T]) -> asyncio.Task[T]: ...

    def composition(self) -> CompositionSnapshot: ...

    def availability(self) -> AvailabilitySnapshot: ...

    def has_binding(self, alias: str) -> bool: ...


class ServiceCaller(Protocol):
    async def __call__(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject: ...
