"""Correlated Workspace clients for the tagged change-capable cohort."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, JsonObject, ServiceError

from ..contracts import workspace as w
from ..contracts import workspace_change as c
from ._service import call

if TYPE_CHECKING:
    from . import Caller


def _correlate(condition: bool) -> None:
    if not condition:
        raise ServiceError(
            "workspace_change_protocol_error",
            "Workspace change response does not match the request",
            {},
        )


class WorkspaceChangeClient:
    def __init__(
        self, caller: Caller, *, expected_provider: str, expected_work_provider: str
    ) -> None:
        w._id(expected_provider, "expected_provider")
        w._id(expected_work_provider, "expected_work_provider")
        self._caller = caller
        self._provider = expected_provider
        self._work_provider = expected_work_provider

    def _run(self, row: JsonObject) -> None:
        if row["protocol"] == "change.v2":
            _correlate(
                cast(JsonObject, row["route_ref"])["provider_instance_id"]
                == self._provider
                and cast(JsonObject, row["key"])["issuer_instance_id"] == self._provider
            )
            if row["work_ref"] is not None:
                _correlate(
                    cast(JsonObject, row["work_ref"])["provider_instance_id"]
                    == self._work_provider
                )

    def _summary(self, row: JsonObject) -> None:
        if row["latest_run"] is not None:
            self._run(cast(JsonObject, row["latest_run"]))

    async def home_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_home_input_v2,
            c.validate_workspace_home_v2,
            "workspace_change_protocol_error",
        )
        _correlate(
            len(cast(list, result["tasks"])) + len(cast(list, result["proposals"]))
            <= cast(int, payload["limit"])
            and (
                result["next_cursor"] is None
                or result["next_cursor"] != payload["cursor"]
            )
        )
        for item in cast(list[JsonObject], result["tasks"]):
            self._summary(item)
        for proposal in cast(list[JsonObject], result["proposals"]):
            if proposal["protocol"] == "change.v2":
                _correlate(
                    cast(JsonObject, proposal["proposal_ref"])["provider_instance_id"]
                    == self._provider
                )
        return result

    async def task_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_task_input_v2,
            c.validate_workspace_task_output_v2,
            "workspace_change_protocol_error",
        )
        _correlate(cast(JsonObject, result["task"])["task_id"] == payload["task_id"])
        _correlate(
            len(cast(list, result["runs"])) <= cast(int, payload["limit"])
            and (
                result["next_cursor"] is None
                or result["next_cursor"] != payload["cursor"]
            )
        )
        for row in cast(list[JsonObject], result["runs"]):
            self._run(row)
        return result

    async def history_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            w.validate_workspace_history_input,
            c.validate_workspace_history_output_v2,
            "workspace_change_protocol_error",
        )
        items = cast(list[JsonObject], result["items"])
        _correlate(len(items) <= cast(int, payload["limit"]))
        for row in items:
            self._summary(row)
        return result

    async def result_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_result_input_v2,
            c.validate_workspace_result_output_v2,
            "workspace_change_protocol_error",
        )
        _correlate(result["result_ref"] == payload["result_ref"])
        ref = cast(JsonObject, result["result_ref"])
        if ref["protocol"] == "change.v2":
            _correlate(
                cast(JsonObject, cast(JsonObject, ref["ref"])["work_ref"])[
                    "provider_instance_id"
                ]
                == self._work_provider
            )
        return result

    async def launch(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_change_launch_input,
            c.validate_workspace_change_launch_output,
            "workspace_change_protocol_error",
        )
        self._launch_result(result)
        return result

    def _launch_result(self, result: JsonObject) -> None:
        if result.get("status") == "pending":
            _correlate(
                cast(JsonObject, result["route_ref"])["provider_instance_id"]
                == self._provider
                and cast(JsonObject, result["key"])["issuer_instance_id"]
                == self._provider
            )
            return
        receipt = cast(JsonObject, result["receipt"])
        _correlate(
            cast(JsonObject, receipt["route_ref"])["provider_instance_id"]
            == self._provider
            and cast(JsonObject, receipt["key"])["issuer_instance_id"] == self._provider
            and cast(JsonObject, cast(JsonObject, receipt["admission"])["work_ref"])[
                "provider_instance_id"
            ]
            == self._work_provider
        )

    def _receipt_owner(self, receipt: JsonObject) -> None:
        action = cast(JsonObject, cast(JsonObject, receipt["input"])["action"])
        result = cast(JsonObject, receipt["result"])
        if result.get("status") == "rejected":
            return
        if action["kind"] == "change_proposal_start":
            self._launch_result(result)
        elif (
            action["kind"] == "change_task_cancel"
            and result["status"] == "already_finished"
        ):
            _correlate(
                cast(JsonObject, result["work_ref"])["provider_instance_id"]
                == self._work_provider
            )

    async def propose(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_change_launch_input,
            c.validate_workspace_change_propose_output,
            "workspace_change_protocol_error",
        )
        _correlate(
            cast(JsonObject, result["proposal_ref"])["provider_instance_id"]
            == self._provider
        )
        return result

    async def apply_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_workspace_apply_input_v2,
            c.validate_workspace_receipt_v2,
            "workspace_change_protocol_error",
        )
        _correlate(
            result["request_id"] == payload["request_id"]
            and result["input"] == {"action": payload["action"]}
            and result["before_revision"] == payload["expected_resource_revision"]
        )
        self._receipt_owner(result)
        return result

    async def requests_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            w.validate_workspace_requests_input,
            c.validate_workspace_requests_output_v2,
            "workspace_change_protocol_error",
        )
        if result["status"] == "done":
            self._receipt_owner(cast(JsonObject, result["receipt"]))
            _correlate(
                cast(JsonObject, result["receipt"])["request_id"]
                == payload["request_id"]
            )
        return result
