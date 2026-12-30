"""Plugin entrypoint for agent-langgraph with checkpoint/HITL and Mermaid UI queries."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import (
    Caller,
    ModelClient,
    ToolsV2Client,
    load_ui_package,
)
from serafima_plugin_sdk.sqlite_store import CommandReceiptStore, open_plugin_sqlite

from .engine import LangGraphAgentService

PLUGIN_ID = "serafima.agent-langgraph"
_PACKAGE = "serafima_agent_langgraph"
_MANIFEST = "resources/contributions.toml"
_LIMIT_KEYS = ("max_model_calls", "max_tool_calls", "max_output_tokens")


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"config.{key} должен быть положительным целым числом")
    return value


def _limits(config: JsonObject) -> dict[str, int]:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = sorted(set(config) - set(_LIMIT_KEYS))
    if unknown:
        raise ConfigError(f"неизвестные ключи config: {', '.join(unknown)}")
    missing = sorted(set(_LIMIT_KEYS) - set(config))
    if missing:
        raise ConfigError(f"отсутствуют ключи config: {', '.join(missing)}")
    return {key: _positive_int(config[key], key) for key in _LIMIT_KEYS}


def _caller(env: PluginEnv, alias: str) -> Caller:
    async def invoke(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await env.call(alias, payload, context)

    return invoke


class AgentLangGraphPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires = {
        "model": "model.complete.v0",
        "tools_list": "tools.list.v2",
        "tools_call": "tools.call.v1",
    }

    def __init__(
        self,
        service: LangGraphAgentService,
        receipts_db_path: Path,
        contributions: tuple = (),
    ) -> None:
        self._service = service
        self._receipts_db_path = receipts_db_path
        self._receipts_conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore(
            table="agent_resume_receipts",
            payload_column="receipt_json",
        )
        self.contributions = contributions
        self.provides = {
            "agent.execute.v1": self._execute_v1,
            "agent.checkpoint.run.v1": self._checkpoint_run,
            "agent.checkpoint.resume.v1": self._checkpoint_resume,
            "agent.checkpoint.list.v1": self._checkpoint_list,
            "agent.checkpoint.request.v1": self._checkpoint_request,
            "agent.graph.mermaid.v1": self._mermaid,
        }

    async def open(self) -> None:
        await self._service.open()
        if self._receipts_conn is None:
            conn = open_plugin_sqlite(self._receipts_db_path)
            self._receipts.ensure_schema(conn, clear_stale_pending=True)
            self._receipts_conn = conn

    async def close(self) -> None:
        if self._receipts_conn is not None:
            self._receipts_conn.close()
            self._receipts_conn = None
        await self._service.close()

    async def _execute_v1(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return await self._service.execute_v1(payload, context)

    async def _checkpoint_run(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        thread_id = payload.get("thread_id")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ServiceError(
                "bad_request", "thread_id должен быть непустой строкой", {}
            )
        messages = payload.get("messages")
        if not isinstance(messages, list):
            raise ServiceError("bad_request", "messages должен быть списком", {})
        interrupt_raw = payload.get("interrupt_before_tools", [])
        if not isinstance(interrupt_raw, list) or not all(
            isinstance(x, str) for x in interrupt_raw
        ):
            raise ServiceError(
                "bad_request", "interrupt_before_tools должен быть списком строк", {}
            )
        return await self._service.run_checkpointed(
            messages=cast("list[JsonObject]", messages),
            invocation_context=cast(
                "JsonObject | None", payload.get("invocation_context")
            ),
            thread_id=thread_id,
            interrupt_before_tools=cast("list[str]", interrupt_raw),
            context=context,
        )

    async def _checkpoint_resume(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        thread_id = payload.get("thread_id")
        decision = payload.get("decision")
        request_id = payload.get("request_id")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ServiceError(
                "bad_request", "thread_id должен быть непустой строкой", {}
            )
        if not isinstance(decision, dict) or not isinstance(
            decision.get("approved"), bool
        ):
            raise ServiceError(
                "bad_request",
                "decision должен быть объектом с булевым полем approved",
                {},
            )
        if (
            isinstance(request_id, str)
            and request_id
            and self._receipts_conn is not None
        ):
            fingerprint = hashlib.sha256(
                json.dumps(
                    {"thread_id": thread_id, "decision": decision},
                    sort_keys=True,
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            existing = self._receipts.check(
                self._receipts_conn,
                request_id,
                fingerprint,
                conflict_message="request_id уже использован для другого resume",
                in_progress_message="resume уже выполняется",
            )
            if existing is not None:
                return existing
            self._receipts.reserve(
                self._receipts_conn,
                request_id,
                fingerprint,
                conflict_message="request_id уже использован для другого resume",
                in_progress_message="resume уже выполняется",
            )
            try:
                outcome = await self._service.resume(
                    thread_id=thread_id,
                    decision=cast(JsonObject, decision),
                    context=context,
                )
            except BaseException as exc:
                unknown_receipt: JsonObject = {
                    "status": "outcome_unknown",
                    "thread_id": thread_id,
                    "error": f"{type(exc).__name__}: {exc}",
                }
                try:
                    self._receipts.finalize(
                        self._receipts_conn, request_id, fingerprint, unknown_receipt
                    )
                except Exception:
                    pass
                raise
            self._receipts.finalize(
                self._receipts_conn, request_id, fingerprint, outcome
            )
            return outcome
        return await self._service.resume(
            thread_id=thread_id,
            decision=cast(JsonObject, decision),
            context=context,
        )

    async def _checkpoint_list(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _ = payload, context
        items = await self._service.list_interrupted_checkpoints()
        return {"engine": "langgraph", "interrupted": items}

    async def _checkpoint_request(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        _ = context
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise ServiceError(
                "bad_request", "request_id должен быть непустой строкой", {}
            )
        if self._receipts_conn is None:
            return {"status": "not_recorded"}
        found, _, receipt = self._receipts.lookup(self._receipts_conn, request_id)
        if not found or receipt is None:
            return {"status": "not_recorded"}
        return {"status": "done", "receipt": receipt}

    async def _mermaid(self, payload: JsonObject, context: CallContext) -> JsonObject:
        _ = payload, context
        return {"engine": "langgraph", "mermaid": self._service.mermaid()}


def create(config: JsonObject, env: PluginEnv) -> AgentLangGraphPlugin:
    limits = _limits(config)
    env.state_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = str(env.state_dir / "checkpoints.sqlite3")
    receipts_path = env.state_dir / "resume_receipts.sqlite3"
    contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
    service = LangGraphAgentService(
        ModelClient(_caller(env, "model")),
        ToolsV2Client(_caller(env, "tools_list"), _caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
        checkpoint_path,
    )
    return AgentLangGraphPlugin(service, receipts_path, contributions)
