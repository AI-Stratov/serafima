from __future__ import annotations

import asyncio
import atexit
import hashlib
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from serafima_plugin_api import (
    CallContext,
    JsonObject,
    PackageIdentity,
    ServiceError,
    json_copy,
)
from serafima_plugin_api.composition import CompositionSnapshot
from serafima_plugin_api.context import canonical_json

from serafima_client_gateway.config import (
    GatewayConfig,
    ConversationConfig,
    UiGatewayConfig,
    UiTextGatewayConfig,
)

CERT_ENV = "SERAFIMA_TEXT_TEST_CERT"
KEY_ENV = "SERAFIMA_TEXT_TEST_KEY"
BEARER_ENV = "SERAFIMA_TEXT_TEST_BEARER"
TOKEN = "test-bearer-token"


def _create_ephemeral_tls_pair() -> tuple[str, str]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="serafima-gw-tls-")).resolve()
    atexit.register(shutil.rmtree, tmp_dir, True)
    cert_path = tmp_dir / "localhost.crt"
    key_path = tmp_dir / "localhost.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1,DNS:localhost",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return str(cert_path), str(key_path)


EPHEMERAL_CERT_FILE, EPHEMERAL_KEY_FILE = _create_ephemeral_tls_pair()


def make_config() -> GatewayConfig:
    return GatewayConfig(
        server_id="gw-test",
        conversations=(
            ConversationConfig(conversation_id="c1", title="Основной"),
            ConversationConfig(conversation_id="c2", title="Второй"),
        ),
        default_conversation_id="c1",
        bind_host="127.0.0.1",
        port=0,
        bearer_env=BEARER_ENV,
        cert_env=CERT_ENV,
        key_env=KEY_ENV,
    )


class FakeAssistant:
    def __init__(self) -> None:
        self.calls: list[tuple[str, JsonObject]] = []
        self.ensure_count = 0
        self.submit_count = 0
        self.turn: JsonObject | None = None
        self.page: JsonObject | None = None
        self.submit_error: ServiceError | None = None
        self.get_error: ServiceError | None = None

    async def ensure(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self.calls.append(("ensure", json_copy(payload)))
        self.ensure_count += 1
        return {
            "conversation_ref": {
                "provider_instance_id": "assistant-test",
                "conversation_id": payload["conversation_id"],
            }
        }

    async def submit(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self.calls.append(("submit", json_copy(payload)))
        if self.submit_error is not None:
            raise self.submit_error
        self.submit_count += 1
        return {
            "conversation_id": payload["conversation_id"],
            "input_id": payload["input_id"],
            "turn_id": f"turn-{self.submit_count}",
            "accepted_seq": self.submit_count,
            "requested_mode": payload["mode"],
            "effective_mode": payload["mode"],
            "target_turn_id": payload.get("target_turn_id"),
            "result": (
                "interrupt_requested" if payload["mode"] == "interrupt" else "queued"
            ),
        }

    async def get(self, payload: JsonObject, context: CallContext | None) -> JsonObject:
        self.calls.append(("get", json_copy(payload)))
        if self.get_error is not None:
            raise self.get_error
        return self.turn or self.turn_view(
            payload["conversation_id"], payload["turn_id"]
        )

    async def cancel(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self.calls.append(("cancel", json_copy(payload)))
        return {
            "conversation_id": payload["conversation_id"],
            "turn_id": payload["turn_id"],
            "state": "cancelled",
            "cancel_requested": True,
        }

    async def history(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self.calls.append(("history", json_copy(payload)))
        if self.page is not None:
            return self.page
        conversation_id = payload["conversation_id"]
        turn = self.turn if self.turn is not None else self.turn_view(conversation_id)
        return {
            "conversation_id": conversation_id,
            "entries": [turn],
            "next_before_entry_seq": None,
        }

    def turn_view(
        self, conversation_id: str, turn_id: str = "turn-1", **over: Any
    ) -> JsonObject:
        view: JsonObject = {
            "turn_id": turn_id,
            "state": "queued",
            "cancel_requested": False,
            "reply_id": None,
            "text": None,
            "handoff": "none",
            "receipt": None,
            "error": None,
            "delivery_error": None,
            "conversation_id": conversation_id,
            "accepted_seq": 1,
            "execution_seq": None,
            "requested_mode": "queued",
            "effective_mode": "queued",
            "target_turn_id": None,
            "context_revision": None,
            "context_basis_sha256": None,
            "prepared_sha256": None,
            "trigger": {
                "source_kind": "user_input",
                "input_id": "in-1",
                "text": "привет",
                "source_ref": f"text:gateway-test:{conversation_id}:in-1",
                "reply_to": {
                    "route": "text:gateway-test",
                    "destination": conversation_id,
                },
            },
        }
        view.update(over)
        return view


class TestEnv:
    def __init__(self, state_dir: Path, services: dict[str, Callable]) -> None:
        self.instance_id = "gateway-test"
        self.state_dir = state_dir
        self.artifact = PackageIdentity(
            distribution="serafima-client-gateway",
            version="0.1.1",
            root_package="serafima_client_gateway",
            source_kind="editable",
            code_sha256="0" * 64,
            wheel_sha256=None,
        )
        self._services = services
        self._instance_json: JsonObject | None = None
        self.spawned: list[asyncio.Task] = []

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        handler = self._services[alias]
        return await handler(json_copy(payload), context)

    async def call_ref(
        self, ref: Any, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        raise ServiceError("not_found", "call_ref не поддерживается в тестах", {})

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        return None

    def spawn(self, coroutine: Any) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self.spawned.append(task)
        return task

    def composition(self) -> Any:
        assert self._instance_json is not None
        return CompositionSnapshot("epoch-test", "rev-test", [self._instance_json])

    def bind_plugin(self, plugin: Any) -> None:
        self._instance_json = {
            "instance_id": self.instance_id,
            "plugin_id": plugin.plugin_id,
            "factory": "serafima_client_gateway.plugin:create_sc",
            "artifact": asdict(self.artifact),
            "provides": sorted(plugin.provides),
            "requires": dict(plugin.requires),
            "bindings": {},
            "contributions": [],
        }
        if hasattr(plugin, "_dispatch_handler"):
            self._services["self_dispatch"] = plugin._dispatch_handler

    async def cancel_spawned(self) -> None:
        for task in self.spawned:
            task.cancel()
        await asyncio.gather(*self.spawned, return_exceptions=True)
        self.spawned.clear()


def build(
    tmp_path: Path,
    monkeypatch,
    *,
    config: GatewayConfig | None = None,
    outcomes: bool = False,
) -> tuple[Any, TestEnv, FakeAssistant]:
    from serafima_client_gateway.plugin import GatewayPlugin, OutcomesGatewayPlugin

    config = config or make_config()
    assistant = FakeAssistant()
    services: dict[str, Callable] = {
        "assistant_ensure": assistant.ensure,
        "assistant_submit": assistant.submit,
        "assistant_get": assistant.get,
        "assistant_cancel": assistant.cancel,
        "assistant_history": assistant.history,
    }
    env = TestEnv(tmp_path / "state", services)
    plugin = (OutcomesGatewayPlugin if outcomes else GatewayPlugin)(config, env)
    env.bind_plugin(plugin)
    monkeypatch.setenv(config.bearer_env, TOKEN)
    monkeypatch.setenv(config.cert_env, EPHEMERAL_CERT_FILE)
    monkeypatch.setenv(config.key_env, EPHEMERAL_KEY_FILE)
    return plugin, env, assistant


def receipt_for(payload: JsonObject, instance: str) -> JsonObject:
    return {
        "message_id": payload["message_id"],
        "handoff": "accepted",
        "channel": "not_observed",
        "intent_sha256": hashlib.sha256(canonical_json(payload).encode()).hexdigest(),
        "receipt_ref": f"text:{instance}:{payload['message_id']}",
    }


UI_SERVER_ID_ENV = "SERAFIMA_UI_TEST_SERVER_ID"


def make_ui_config() -> UiGatewayConfig:
    return UiGatewayConfig(
        server_id_env=UI_SERVER_ID_ENV,
        bind_host="127.0.0.1",
        port=0,
        bearer_env=BEARER_ENV,
        cert_env=CERT_ENV,
        key_env=KEY_ENV,
    )


def make_ui_text_config() -> UiTextGatewayConfig:
    base = make_ui_config()
    return UiTextGatewayConfig(
        server_id_env=base.server_id_env,
        bind_host=base.bind_host,
        port=base.port,
        bearer_env=base.bearer_env,
        cert_env=base.cert_env,
        key_env=base.key_env,
        conversations=(
            ConversationConfig(conversation_id="c1", title="Основной"),
            ConversationConfig(conversation_id="c2", title="Второй"),
        ),
        default_conversation_id="c1",
    )


def make_ui_text_d_config(server_id: str = "ui-gw-test") -> GatewayConfig:
    config = make_ui_text_config()
    return GatewayConfig(
        server_id=server_id,
        conversations=config.conversations,
        default_conversation_id=config.default_conversation_id,
        bind_host=config.bind_host,
        port=config.port,
        bearer_env=config.bearer_env,
        cert_env=config.cert_env,
        key_env=config.key_env,
    )


def build_ui(
    tmp_path: Path,
    monkeypatch,
    *,
    text: bool = False,
    handlers: dict[str, Callable] | None = None,
    outcomes: bool = False,
) -> tuple[Any, TestEnv, FakeAssistant]:

    from serafima_client_gateway.plugin import (
        create_ui,
        create_ui_text_sc,
        create_ui_text_outcomes,
    )

    services: dict[str, Callable] = dict(handlers or {})
    assistant = FakeAssistant()
    for alias, method in (
        ("assistant_ensure", "ensure"),
        ("assistant_submit", "submit"),
        ("assistant_get", "get"),
        ("assistant_cancel", "cancel"),
        ("assistant_history", "history"),
    ):
        services.setdefault(alias, getattr(assistant, method))

    async def not_configured(payload: JsonObject, context: Any = None) -> JsonObject:
        raise ServiceError("not_found", "каталог не настроен в тесте", {})

    for alias in (
        "catalog_read",
        "catalog_query",
        "catalog_command",
        "catalog_docs_read",
    ):
        services.setdefault(alias, not_configured)
    env = TestEnv(tmp_path / "state", services)
    config: JsonObject = {
        "server_id_env": UI_SERVER_ID_ENV,
        "bind_host": "127.0.0.1",
        "port": 0,
        "bearer_env": BEARER_ENV,
        "cert_env": CERT_ENV,
        "key_env": KEY_ENV,
    }
    if text:
        config["conversations"] = [
            {"conversation_id": "c1", "title": "Основной"},
            {"conversation_id": "c2", "title": "Второй"},
        ]
        config["default_conversation_id"] = "c1"
    plugin = (
        (create_ui_text_outcomes if outcomes else create_ui_text_sc)(config, env)
        if text
        else create_ui(config, env)
    )
    env.bind_plugin(plugin)
    monkeypatch.setenv(UI_SERVER_ID_ENV, "ui-gw-test")
    monkeypatch.setenv(BEARER_ENV, TOKEN)
    monkeypatch.setenv(CERT_ENV, EPHEMERAL_CERT_FILE)
    monkeypatch.setenv(KEY_ENV, EPHEMERAL_KEY_FILE)
    return plugin, env, assistant
