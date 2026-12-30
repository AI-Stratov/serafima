from __future__ import annotations

from typing import TYPE_CHECKING, Awaitable, Callable, cast

from serafima_plugin_api import CallContext, ConfigError, PluginEnv, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import validate_text_request
from serafima_plugin_sdk.clients.assistant_ar import ARAssistantClient
from serafima_plugin_sdk.clients.assistant_sc import ScopedAssistantClient

from .config import GatewayConfig
from .projection import get_entry, history_entries, map_service_error

if TYPE_CHECKING:
    from serafima_plugin_sdk.clients import Caller

ConversationAuthorizer = Callable[[str, CallContext | None], Awaitable[None]]


def _caller(env: PluginEnv, alias: str) -> "Caller":
    async def invoke(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await env.call(alias, payload, context)

    return invoke


class DispatchService:
    def __init__(
        self,
        env: PluginEnv,
        config: GatewayConfig,
        *,
        authorize: ConversationAuthorizer | None = None,
        ensure_conversation: bool = True,
    ) -> None:
        self._env = env
        self._config = config
        self._closing = False
        self._authorize = authorize
        self._ensure_conversation = ensure_conversation
        self._ensure = ScopedAssistantClient(_caller(env, "assistant_ensure"))
        self._submit = ScopedAssistantClient(_caller(env, "assistant_submit"))
        self._get = ARAssistantClient(_caller(env, "assistant_get"))
        self._cancel = ScopedAssistantClient(_caller(env, "assistant_cancel"))
        self._history = ARAssistantClient(_caller(env, "assistant_history"))

    def close(self) -> None:
        self._closing = True

    async def handle(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if self._closing:
            raise ServiceError("stopping", "gateway останавливается", {})
        try:
            request = validate_text_request(json_copy(payload), "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        conversation_id = cast(str, request["conversation_id"])
        if self._authorize is not None:
            await self._authorize(conversation_id, context)
        elif conversation_id not in self._config.conversation_ids:
            raise ServiceError("not_found", "разговор не настроен в этом gateway", {})
        try:
            if self._ensure_conversation:
                await self._ensure.ensure({"conversation_id": conversation_id}, context)
            op = request["op"]
            if op == "submit":
                return await self._submit_op(request, context)
            if op == "get":
                return await get_entry(
                    self._get,
                    conversation_id,
                    cast(str, request["turn_id"]),
                    context,
                )
            if op == "cancel":
                return await self._cancel.cancel(
                    {
                        "conversation_id": conversation_id,
                        "turn_id": request["turn_id"],
                    },
                    context,
                )
            return await self._history_op(request, context)
        except ServiceError as exc:
            raise map_service_error(exc) from exc

    async def _submit_op(
        self, request: JsonObject, context: CallContext | None
    ) -> JsonObject:
        instance = self._env.instance_id
        payload: JsonObject = {
            "conversation_id": request["conversation_id"],
            "input_id": request["input_id"],
            "text": request["text"],
            "source_ref": f"text:{instance}:{request['conversation_id']}:{request['input_id']}",
            "reply_to": {
                "route": f"text:{instance}",
                "destination": request["conversation_id"],
            },
            "mode": request["mode"],
        }
        if request["mode"] == "interrupt":
            payload["target_turn_id"] = request["target_turn_id"]
        return await self._submit.submit(payload, context)

    async def _history_op(
        self, request: JsonObject, context: CallContext | None
    ) -> JsonObject:
        payload: JsonObject = {
            "conversation_id": request["conversation_id"],
            "before_entry_seq": request["before_seq"],
            "limit": request["limit"],
        }
        page = await self._history.history_v2(payload, context)
        entries, next_before_seq = history_entries(
            page,
            before_seq=cast("int | None", request["before_seq"]),
            limit=cast(int, request["limit"]),
        )
        return {"entries": entries, "next_before_seq": next_before_seq}
