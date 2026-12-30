"""Personal assistant gateway with GitLab V1 and credential.v2 channels."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from fastapi import FastAPI
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk.connection_store import (
    TokenOnlyConnectionStore,
    UrlTokenOnlyConnectionStore,
    resolve_connection_directory,
)
from serafima_plugin_sdk.credential_v2 import (
    CredentialAdapter,
    CredentialDescriptor,
    CredentialV2,
    TokenStoreCredentialAdapter,
)

from .config import (
    GatewayConfig,
    UiTextPersonalGatewayConfig,
    parse_ui_text_personal_config,
)
from .plugin import UiTextGatewayPlugin
from .ui_server import create_ui_app
from .ui_wire import PushHub, build_ui_hello, d_hello


@dataclass(frozen=True)
class CredentialSourceSpec:
    config_attr: str
    descriptor: CredentialDescriptor
    dir_label: str
    db_name: str
    token_prefix: str
    unavailable_message: str
    bad_request_message: str
    invalid_token_message: str
    stale_token_message: str


_CREDENTIAL_V2_SPECS: tuple[CredentialSourceSpec, ...] = (
    CredentialSourceSpec(
        "jira_connection_dir_env",
        CredentialDescriptor("jira", "jira.token", 16_384, ("replace", "remove")),
        "подключения Jira",
        "jira_connection.sqlite3",
        "j",
        "Хранилище подключения Jira недоступно",
        "Некорректные данные подключения Jira",
        "Некорректный токен Jira",
        "Состояние токена Jira уже изменилось",
    ),
    CredentialSourceSpec(
        "confluence_connection_dir_env",
        CredentialDescriptor(
            "confluence", "confluence.token", 16_384, ("replace", "remove")
        ),
        "подключения Confluence",
        "confluence_connection.sqlite3",
        "c",
        "Хранилище подключения Confluence недоступно",
        "Некорректные данные подключения Confluence",
        "Некорректный токен Confluence",
        "Состояние токена Confluence уже изменилось",
    ),
    CredentialSourceSpec(
        "voice_connection_dir_env",
        CredentialDescriptor(
            "voice_bridge", "voice.stt_token", 16_384, ("replace", "remove")
        ),
        "настроек голоса",
        "voice_connection.sqlite3",
        "v",
        "Хранилище настроек голоса недоступно",
        "Некорректные настройки голоса",
        "Некорректный токен голосового сервиса",
        "Состояние токена голосового сервиса уже изменилось",
    ),
    CredentialSourceSpec(
        "sentry_connection_dir_env",
        CredentialDescriptor("sentry", "sentry.token", 16_384, ("replace", "remove")),
        "подключения Sentry",
        "sentry_connection.sqlite3",
        "n",
        "Хранилище подключения Sentry недоступно",
        "Некорректные данные подключения Sentry",
        "Некорректный токен Sentry",
        "Состояние токена Sentry уже изменилось",
    ),
    CredentialSourceSpec(
        "mail_calendar_connection_dir_env",
        CredentialDescriptor(
            "mail_calendar", "mail_calendar.secret", 16_384, ("replace", "remove")
        ),
        "подключения почты и календаря",
        "mail_calendar_connection.sqlite3",
        "m",
        "Хранилище подключения почты и календаря недоступно",
        "Некорректные данные подключения почты и календаря",
        "Некорректный секрет почты и календаря",
        "Состояние секрета почты и календаря уже изменилось",
    ),
    CredentialSourceSpec(
        "telegram_connection_dir_env",
        CredentialDescriptor(
            "telegram", "telegram.session", 16_384, ("replace", "remove")
        ),
        "подключения Telegram",
        "telegram_connection.sqlite3",
        "t",
        "Хранилище подключения Telegram недоступно",
        "Некорректные данные подключения Telegram",
        "Некорректный секрет сессии Telegram",
        "Состояние сессии Telegram уже изменилось",
    ),
)


class PersonalAssistantGatewayPlugin(UiTextGatewayPlugin):
    def __init__(self, config: UiTextPersonalGatewayConfig, env: PluginEnv) -> None:
        super().__init__(config, env)
        self._gitlab_store: UrlTokenOnlyConnectionStore | None = None
        self._credential_v2: CredentialV2 | None = None
        self._push_hub = PushHub()
        self.provides = {
            **self.provides,
            "gateway.ui.push.v1": self._push_ui_event,
        }

    async def _push_ui_event(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or set(payload) != {"topic", "payload"}:
            raise ServiceError("bad_request", "Ожидаются поля topic и payload", {})
        topic = payload.get("topic")
        event_payload = payload.get("payload")
        if not isinstance(topic, str) or not isinstance(event_payload, dict):
            raise ServiceError("bad_request", "Некорректные данные события UI", {})
        delivered = await self._push_hub.publish(topic, cast(JsonObject, event_payload))
        return {"delivered": delivered}

    def _close_after(self) -> None:
        self._gitlab_store = None
        self._credential_v2 = None
        super()._close_after()

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        super()._prepare(environ, server_id, bearer)
        config = cast(UiTextPersonalGatewayConfig, self._config)
        try:
            if config.gitlab_connection_dir_env is not None:
                self._gitlab_store = UrlTokenOnlyConnectionStore(
                    resolve_connection_directory(
                        config.gitlab_connection_dir_env,
                        environ,
                        label="подключения GitLab",
                    ),
                    url_label="GitLab",
                    unavailable_message="Хранилище подключения GitLab недоступно",
                    bad_request_message="Некорректные данные подключения GitLab",
                )
            adapters: list[CredentialAdapter] = []
            for spec in _CREDENTIAL_V2_SPECS:
                env_var = getattr(config, spec.config_attr)
                if env_var is None:
                    continue
                store = TokenOnlyConnectionStore(
                    resolve_connection_directory(
                        env_var, environ, label=spec.dir_label
                    ),
                    spec.db_name,
                    token_prefix=spec.token_prefix,
                    unavailable_message=spec.unavailable_message,
                    bad_request_message=spec.bad_request_message,
                    invalid_token_message=spec.invalid_token_message,
                    stale_token_message=spec.stale_token_message,
                )
                adapters.append(TokenStoreCredentialAdapter(spec.descriptor, store))
            self._credential_v2 = CredentialV2(adapters) if adapters else None
        except BaseException:
            self._close_after()
            raise

    def _build_app(self, bearer: str) -> FastAPI:
        text_config = cast(GatewayConfig, self._text_config)
        hello = build_ui_hello(
            self._require_server_id(),
            d_hello(text_config, self._text_protocol),
            directory_enabled=self._directory_handler() is not None,
        )
        features = [*cast(list, hello["features"]), "events.push.v1"]
        if self._gitlab_store is not None:
            features.append("gitlab.credentials.v1")
        hello["features"] = features
        return create_ui_app(
            self._env,
            hello,
            bearer,
            d_config=text_config,
            text_protocol=self._text_protocol,
            credential_handler=(
                self._gitlab_credential_command
                if self._gitlab_store is not None
                else None
            ),
            credential_v2=self._credential_v2,
            directory_handler=self._directory_handler(),
            ensure_conversations=self._ensure_issued_conversations(),
            push_hub=self._push_hub,
        )

    async def _gitlab_credential_command(
        self, op: str, payload: JsonObject
    ) -> JsonObject:
        if (
            not isinstance(payload, dict)
            or set(payload) != {"instance_id", "input"}
            or not isinstance(payload["input"], dict)
        ):
            raise ServiceError("bad_request", "Некорректные данные подключения", {})
        if payload["instance_id"] != "gitlab":
            raise ServiceError(
                "unavailable", "Подключение недоступно в выбранной области", {}
            )
        store = self._gitlab_store
        if store is None:
            raise ServiceError("unavailable", "Управление подключением недоступно", {})
        if op == "gitlab.credentials.replace":
            return store.replace(payload["input"])
        if op == "gitlab.credentials.remove":
            return store.remove(payload["input"])
        raise ServiceError("unsupported", "Операция подключения не поддерживается", {})


def create(config: JsonObject, env: PluginEnv) -> PersonalAssistantGatewayPlugin:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return PersonalAssistantGatewayPlugin(parse_ui_text_personal_config(config), env)
