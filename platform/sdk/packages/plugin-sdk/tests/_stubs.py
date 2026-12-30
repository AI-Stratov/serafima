from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from serafima_plugin_api import CallContext, JsonObject, ServiceError, ServiceRef


@dataclass(frozen=True)
class StubCall:
    ref: ServiceRef
    payload: JsonObject
    context: CallContext | None


class StubCaller:
    """In-memory stub caller for plugin SDK unit tests."""

    def __init__(
        self, results: Mapping[str, JsonObject | ServiceError] | None = None
    ) -> None:
        self._results = dict(results or {})
        self.calls: list[StubCall] = []

    async def __call__(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        self.calls.append(StubCall(ref, payload, context))
        outcome = self._results.get(ref.contract)
        if isinstance(outcome, ServiceError):
            raise outcome
        if outcome is None:
            raise ServiceError(
                "unsupported", f"stub не заготовил ответ для {ref.contract}", {}
            )
        return outcome
