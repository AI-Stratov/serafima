"""Validated client for optional workspace services."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject, canonical_json

from ..contracts.work import validate_work_result_read_output
from ..contracts.workspace import (
    validate_workspace_apply_input,
    validate_workspace_directory_output,
    validate_workspace_discussions_output,
    validate_workspace_empty_input,
    validate_workspace_history_input,
    validate_workspace_history_output,
    validate_workspace_home_output,
    validate_workspace_launch_input,
    validate_workspace_launch_output,
    validate_workspace_propose_input,
    validate_workspace_propose_output,
    validate_workspace_receipt,
    validate_workspace_requests_input,
    validate_workspace_requests_output,
    validate_workspace_result_input,
    validate_workspace_task_input,
    validate_workspace_task_output,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "workspace_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


class WorkspaceClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def conversations(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_workspace_empty_input,
            validate_workspace_directory_output,
            _PROTOCOL_ERROR,
        )

    async def home(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_workspace_empty_input,
            validate_workspace_home_output,
            _PROTOCOL_ERROR,
        )

    async def history(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_history_input,
            validate_workspace_history_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            len(cast(list[JsonObject], result["items"])) <= cast(int, payload["limit"]),
            "История превышает запрошенную страницу",
        )
        return result

    async def task(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_task_input,
            validate_workspace_task_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            cast(JsonObject, result["task"])["task_id"] == payload["task_id"],
            "Ответ относится к другой задаче",
        )
        return result

    async def discussions(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_history_input,
            validate_workspace_discussions_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            len(cast(list[JsonObject], result["items"])) <= cast(int, payload["limit"]),
            "Разговоры превышают запрошенную страницу",
        )
        return result

    async def result(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_result_input,
            validate_work_result_read_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["accepted_result_ref"] == payload["accepted_result_ref"],
            "Ответ относится к другому результату",
        )
        return result

    async def apply(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_apply_input,
            validate_workspace_receipt,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["request_id"] == payload["request_id"]
            and result["input"] == {"action": payload["action"]}
            and result["before_revision"] == payload["expected_resource_revision"],
            "Receipt не соответствует запросу",
        )
        return result

    async def requests(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_requests_input,
            validate_workspace_requests_output,
            _PROTOCOL_ERROR,
        )
        if result["status"] == "done":
            _correlate(
                cast(JsonObject, result["receipt"])["request_id"]
                == payload["request_id"],
                "Receipt относится к другому запросу",
            )
        return result

    async def launch(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_workspace_launch_input,
            validate_workspace_launch_output,
            _PROTOCOL_ERROR,
        )
        admission = cast(JsonObject, result["admission"])
        _correlate(
            admission["key"] == cast(JsonObject, payload["accept_input"])["key"]
            and admission["intent_sha256"]
            == hashlib.sha256(
                canonical_json(cast(JsonObject, payload["accept_input"])).encode()
            ).hexdigest(),
            "Admission относится к другому поручению",
        )
        return result

    async def propose(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_workspace_propose_input,
            validate_workspace_propose_output,
            _PROTOCOL_ERROR,
        )
