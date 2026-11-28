from __future__ import annotations

from serafima_plugin_api import CallContext
from serafima_plugin_api.context import JsonObject

from .services import (
    bad_request,
    exact_object,
    valid_case,
    valid_request_id,
    valid_revision,
)
from .storage import Storage

_HISTORY_LIMIT = (1, 100)
_UI_HISTORY_LIMIT = 10


class SettingsService:

    def __init__(self, storage: Storage, instance_id: str) -> None:
        self._storage = storage
        self._instance_id = instance_id

    async def set_case(self, payload: JsonObject, context: CallContext) -> JsonObject:
        body = exact_object(
            payload,
            {"request_id", "case", "expected_resource_revision"},
            "input",
        )
        return self._storage.set_case(
            valid_request_id(body.get("request_id")),
            valid_case(body.get("case")),
            valid_revision(body.get("expected_resource_revision")),
            instance_id=self._instance_id,
        )

    async def history(self, payload: JsonObject, context: CallContext) -> JsonObject:
        body = exact_object(payload, {"limit"}, "input")
        limit = body.get("limit")
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise bad_request("input.limit должен быть целым числом")
        if not _HISTORY_LIMIT[0] <= limit <= _HISTORY_LIMIT[1]:
            raise bad_request("input.limit вне диапазона 1..100")
        return {"changes": self._storage.history(limit)}

    async def ui_history(self, payload: JsonObject, context: CallContext) -> JsonObject:
        exact_object(payload, set(), "input")
        return {"changes": self._storage.history(_UI_HISTORY_LIMIT)}
