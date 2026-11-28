from __future__ import annotations

import asyncio
import os

from typing import cast

from fastapi import FastAPI
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import load_contributions

from .config import (
    GatewayConfig,
    UiGatewayConfig,
    UiTextGatewayConfig,
    parse_config,
    parse_ui_config,
    parse_ui_text_config,
    read_secret_env,
    read_server_id,
)
from .dispatch import DispatchService, ConversationAuthorizer
from .receipts import ReceiptStore, StoreUnavailable
from .server import create_app
from .transport import TransportServer, await_shutdown
from .ui_server import create_ui_app
from .ui_wire import build_ui_hello, d_hello, DirectoryHandler
from .wire import PROTOCOL, OUTCOMES_PROTOCOL

_PACKAGE = "serafima_client_gateway"
_MANIFEST = "resources/contributions.toml"


def create_sc(config: JsonObject, env: PluginEnv) -> "GatewayPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    parsed = parse_config(config)
    return GatewayPlugin(
        parsed,
        env,
        load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact),
    )


class GatewayPlugin:
    _outcomes = False
    _change_outcomes = False
    _model_selection = False
    _text_protocol = PROTOCOL
    _dispatch_contract = "text.dispatch.v0"
    api_version = "0.1"
    plugin_id = "serafima.client-gateway"
    requires = {
        "self_dispatch": "text.dispatch.v0",
        "assistant_ensure": "assistant.conversation.ensure.v1",
        "assistant_submit": "assistant.submit.v1",
        "assistant_cancel": "assistant.cancel.v1",
        "assistant_get": "assistant.get.v2",
        "assistant_history": "assistant.history.v2",
    }

    def __init__(
        self, config: GatewayConfig, env: PluginEnv, contributions: tuple = ()
    ) -> None:
        self._config = config
        self._env = env
        self.contributions = contributions
        self._closing = False
        self._dispatch: DispatchService | None = None
        self._receipts: ReceiptStore | None = None
        self._server: TransportServer | None = None
        self._serve_task: asyncio.Task | None = None
        self.provides = {
            self._dispatch_contract: self._dispatch_handler,
            "text.gateway.status.v0": self._status,
            "delivery.offer.v0": self._offer,
            "delivery.lookup.v0": self._lookup,
        }

    async def open(self) -> None:
        bearer, certfile, keyfile = read_secret_env(self._config, dict(os.environ))
        try:
            receipts = ReceiptStore(
                self._env.state_dir,
                self._env.instance_id,
                self._config.conversation_ids,
            )
        except StoreUnavailable as exc:
            raise ConfigError(f"receipt store не открылся: {exc}") from exc
        self._receipts = receipts
        try:
            self._dispatch = DispatchService(
                self._env,
                self._config,
                outcomes=self._outcomes,
                change_outcomes=self._change_outcomes,
                model_selection=self._model_selection,
            )
            self._server = TransportServer(
                create_app(
                    self._config,
                    self._env,
                    "self_dispatch",
                    "assistant_ensure",
                    bearer,
                    protocol=self._text_protocol,
                ),
                self._config.bind_host,
                self._config.port,
                certfile,
                keyfile,
            )
            self._server.prepare()
        except BaseException:

            dispatch, self._dispatch = self._dispatch, None
            if dispatch is not None:
                dispatch.close()
            server, self._server = self._server, None
            if server is not None:
                server.close()
            opened, self._receipts = self._receipts, None
            if opened is not None:
                opened.close()
            raise

    async def run(self) -> None:
        server = self._require_server()
        serve = asyncio.create_task(server.serve(), name="serafima-text-gateway")
        self._serve_task = serve
        try:

            await asyncio.shield(serve)
        except asyncio.CancelledError:

            server.request_stop()
            try:
                await asyncio.wait_for(asyncio.shield(serve), timeout=4)
            except asyncio.TimeoutError:
                serve.cancel()
                await asyncio.gather(serve, return_exceptions=True)
            raise
        if not self._closing:
            raise RuntimeError("transport завершился до остановки gateway")

    async def close(self) -> None:
        self._closing = True
        if self._dispatch is not None:
            self._dispatch.close()
        server = self._server
        if server is not None:
            server.request_stop()
            task, self._serve_task = self._serve_task, None
            if task is not None and not task.done():
                await await_shutdown(task)
            server.close()
        receipts, self._receipts = self._receipts, None
        if receipts is not None:
            receipts.close()

    def _require_server(self) -> TransportServer:
        if self._server is None:
            raise RuntimeError("server не открыт")
        return self._server

    def _require_receipts(self) -> ReceiptStore:
        if self._receipts is None:
            raise ServiceError("failed", "receipt store недоступен", {})
        return self._receipts

    async def _dispatch_handler(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        dispatch = self._dispatch
        if dispatch is None:
            raise ServiceError("failed", "dispatch не открыт", {})
        return await dispatch.handle(json_copy(payload), context)

    async def _status(self, payload: JsonObject, context: CallContext) -> JsonObject:
        if payload != {}:
            raise ServiceError("bad_request", "input должен быть пустым объектом", {})
        server = self._server
        return {
            "server_id": self._config.server_id,
            "transport_listening": server.transport_listening if server else False,
            "host": self._config.bind_host,
            "port": server.port if server else self._config.port,
        }

    async def _offer(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return self._require_receipts().offer(json_copy(payload))
        except StoreUnavailable as exc:
            raise ServiceError("failed", "receipt store недоступен", {}) from exc

    async def _lookup(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return self._require_receipts().lookup(json_copy(payload))
        except StoreUnavailable as exc:
            raise ServiceError("failed", "receipt store недоступен", {}) from exc


UI_CATALOG_REQUIRES = {
    "catalog_read": "ui.catalog.read.v1",
    "catalog_query": "ui.catalog.query.v1",
    "catalog_command": "ui.catalog.command.v1",
    "catalog_docs_read": "ui.catalog.docs_read.v1",
}

_TEXT_REQUIRES = {
    "self_dispatch": "text.dispatch.v0",
    "assistant_ensure": "assistant.conversation.ensure.v1",
    "assistant_submit": "assistant.submit.v1",
    "assistant_cancel": "assistant.cancel.v1",
    "assistant_get": "assistant.get.v2",
    "assistant_history": "assistant.history.v2",
}


def create_ui(config: JsonObject, env: PluginEnv) -> "UiGatewayPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return UiGatewayPlugin(parse_ui_config(config), env)


def create_ui_text_sc(config: JsonObject, env: PluginEnv) -> "UiTextGatewayPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return UiTextGatewayPlugin(parse_ui_text_config(config), env)


def create_outcomes(config: JsonObject, env: PluginEnv) -> "OutcomesGatewayPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return OutcomesGatewayPlugin(
        parse_config(config),
        env,
        load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact),
    )


def create_ui_text_outcomes(
    config: JsonObject, env: PluginEnv
) -> "UiTextOutcomesGatewayPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return UiTextOutcomesGatewayPlugin(parse_ui_text_config(config), env)


_OUTCOMES_REQUIRES = {
    **_TEXT_REQUIRES,
    "self_dispatch": "text.dispatch.v1",
    "assistant_get": "assistant.get.v3",
    "assistant_history": "assistant.history.v3",
}


class OutcomesGatewayPlugin(GatewayPlugin):
    _outcomes = True
    _text_protocol = OUTCOMES_PROTOCOL
    _dispatch_contract = "text.dispatch.v1"
    requires = _OUTCOMES_REQUIRES


class UiGatewayPlugin:

    api_version = "0.1"
    plugin_id = "serafima.ui-gateway"
    requires = UI_CATALOG_REQUIRES

    contributions: tuple = ()

    def __init__(self, config: UiGatewayConfig, env: PluginEnv) -> None:
        self._config = config
        self._env = env
        self._closing = False
        self._server_id: str | None = None
        self._server: TransportServer | None = None
        self._serve_task: asyncio.Task | None = None
        self.provides = {"ui.gateway.status.v0": self._status}

    async def open(self) -> None:
        environ = dict(os.environ)

        server_id = read_server_id(self._config, environ)
        bearer, certfile, keyfile = read_secret_env(self._config, environ)
        try:
            self._server_id = server_id
            self._prepare(environ, server_id, bearer)
            self._server = TransportServer(
                self._build_app(bearer),
                self._config.bind_host,
                self._config.port,
                certfile,
                keyfile,
            )
            self._server.prepare()
        except BaseException:

            server, self._server = self._server, None
            if server is not None:
                server.close()
            self._close_state()
            self._close_after()
            raise

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        return None

    def _build_app(self, bearer: str) -> FastAPI:
        hello = build_ui_hello(self._require_server_id(), None)
        return create_ui_app(self._env, hello, bearer)

    async def run(self) -> None:
        server = self._require_server()
        serve = asyncio.create_task(server.serve(), name="serafima-ui-gateway")
        self._serve_task = serve
        try:

            await asyncio.shield(serve)
        except asyncio.CancelledError:

            server.request_stop()
            try:
                await asyncio.wait_for(asyncio.shield(serve), timeout=4)
            except asyncio.TimeoutError:
                serve.cancel()
                await asyncio.gather(serve, return_exceptions=True)
            raise
        if not self._closing:
            raise RuntimeError("transport завершился до остановки gateway")

    async def close(self) -> None:
        self._closing = True
        self._close_state()
        server = self._server
        if server is not None:
            server.request_stop()
            task, self._serve_task = self._serve_task, None
            if task is not None and not task.done():
                await await_shutdown(task)
            server.close()
        self._close_after()

    def _close_state(self) -> None:
        return None

    def _close_after(self) -> None:
        return None

    def _require_server(self) -> TransportServer:
        if self._server is None:
            raise RuntimeError("server не открыт")
        return self._server

    def _require_server_id(self) -> str:
        if self._server_id is None:
            raise ServiceError("failed", "gateway не открыт", {})
        return self._server_id

    async def _status(self, payload: JsonObject, context: CallContext) -> JsonObject:
        if payload != {}:
            raise ServiceError("bad_request", "input должен быть пустым объектом", {})
        server = self._server
        return {
            "server_id": self._require_server_id(),
            "transport_listening": server.transport_listening if server else False,
            "host": self._config.bind_host,
            "port": server.port if server else self._config.port,
        }


class UiTextGatewayPlugin(UiGatewayPlugin):
    _outcomes = False
    _change_outcomes = False
    _model_selection = False
    _text_protocol = PROTOCOL
    _dispatch_contract = "text.dispatch.v0"

    api_version = "0.1"
    plugin_id = "serafima.ui-gateway-text"
    requires = {**UI_CATALOG_REQUIRES, **_TEXT_REQUIRES}

    def __init__(self, config: UiTextGatewayConfig, env: PluginEnv) -> None:
        super().__init__(config, env)
        self._text_config: GatewayConfig | None = None
        self._dispatch: DispatchService | None = None
        self._receipts: ReceiptStore | None = None
        self.provides = {
            **self.provides,
            self._dispatch_contract: self._dispatch_handler,
            "text.gateway.status.v0": self._status,
            "delivery.offer.v0": self._offer,
            "delivery.lookup.v0": self._lookup,
        }

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        config = cast(UiTextGatewayConfig, self._config)
        self._text_config = GatewayConfig(
            server_id=server_id,
            conversations=config.conversations,
            default_conversation_id=config.default_conversation_id,
            bind_host=config.bind_host,
            port=config.port,
            bearer_env=config.bearer_env,
            cert_env=config.cert_env,
            key_env=config.key_env,
        )
        try:
            self._receipts = ReceiptStore(
                self._env.state_dir,
                self._env.instance_id,
                self._receipt_destinations(),
            )
        except StoreUnavailable as exc:
            raise ConfigError(f"receipt store не открылся: {exc}") from exc
        self._dispatch = DispatchService(
            self._env,
            self._text_config,
            outcomes=self._outcomes,
            authorize=self._dispatch_authorizer(),
            ensure_conversation=self._ensure_issued_conversations(),
            change_outcomes=self._change_outcomes,
            model_selection=self._model_selection,
        )

    def _ensure_issued_conversations(self) -> bool:
        return True

    def _receipt_destinations(self) -> frozenset[str] | None:
        return cast(GatewayConfig, self._text_config).conversation_ids

    def _dispatch_authorizer(self) -> ConversationAuthorizer | None:
        return None

    def _directory_handler(self) -> DirectoryHandler | None:
        return None

    def _build_app(self, bearer: str) -> FastAPI:
        text_config = cast(GatewayConfig, self._text_config)
        hello = build_ui_hello(
            self._require_server_id(),
            d_hello(text_config, self._text_protocol),
            directory_enabled=self._directory_handler() is not None,
        )
        return create_ui_app(
            self._env,
            hello,
            bearer,
            d_config=text_config,
            text_protocol=self._text_protocol,
            directory_handler=self._directory_handler(),
        )

    async def _dispatch_handler(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        dispatch = self._dispatch
        if dispatch is None:
            raise ServiceError("failed", "dispatch не открыт", {})
        return await dispatch.handle(json_copy(payload), context)

    async def _offer(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return self._require_receipts().offer(json_copy(payload))
        except StoreUnavailable as exc:
            raise ServiceError("failed", "receipt store недоступен", {}) from exc

    async def _lookup(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            return self._require_receipts().lookup(json_copy(payload))
        except StoreUnavailable as exc:
            raise ServiceError("failed", "receipt store недоступен", {}) from exc

    def _require_receipts(self) -> ReceiptStore:
        if self._receipts is None:
            raise ServiceError("failed", "receipt store недоступен", {})
        return self._receipts

    def _close_state(self) -> None:
        dispatch, self._dispatch = self._dispatch, None
        if dispatch is not None:
            dispatch.close()

    def _close_after(self) -> None:
        receipts, self._receipts = self._receipts, None
        if receipts is not None:
            receipts.close()


class UiTextOutcomesGatewayPlugin(UiTextGatewayPlugin):
    _outcomes = True
    _text_protocol = OUTCOMES_PROTOCOL
    _dispatch_contract = "text.dispatch.v1"
    requires = {**UI_CATALOG_REQUIRES, **_OUTCOMES_REQUIRES}


def create_ui_text_cabinet(
    config: JsonObject, env: PluginEnv
) -> UiTextOutcomesGatewayPlugin:
    from .cabinet import create

    return create(config, env)


def create_ui_text_workspace(
    config: JsonObject, env: PluginEnv
) -> UiTextOutcomesGatewayPlugin:
    from .workspace_gateway import create

    return create(config, env)


def create_ui_text_workspace_cabinet(
    config: JsonObject, env: PluginEnv
) -> UiTextOutcomesGatewayPlugin:
    from .workspace_gateway import create_cabinet

    return create_cabinet(config, env)


def create_ui_text_identity(
    config: JsonObject, env: PluginEnv
) -> UiTextOutcomesGatewayPlugin:
    from .directory_gateway import create

    return create(config, env)


def create_ui_text_identity_cabinet(
    config: JsonObject, env: PluginEnv
) -> UiTextOutcomesGatewayPlugin:
    from .directory_gateway import create_cabinet

    return create_cabinet(config, env)


def create_ui_text_personal_assistant(
    config: JsonObject, env: PluginEnv
) -> UiTextGatewayPlugin:
    from .assistant_gateway import create

    return create(config, env)
