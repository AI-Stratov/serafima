from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import AddressValueError, IPv4Address
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")

CONFIG_KEYS = frozenset(
    {
        "server_id",
        "conversations",
        "default_conversation_id",
        "bind_host",
        "port",
        "bearer_env",
        "cert_env",
        "key_env",
    }
)


def _nonempty(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where} должен быть непустой строкой")
    return value


def _id(value: object, where: str) -> str:
    if not isinstance(value, str) or _ID_PATTERN.fullmatch(value) is None:
        raise ConfigError(f"{where} должен быть Id [a-z0-9][a-z0-9_-]{{0,63}}")
    return value


@dataclass(frozen=True)
class ConversationConfig:
    conversation_id: str
    title: str


@dataclass(frozen=True)
class GatewayConfig:
    server_id: str
    conversations: tuple[ConversationConfig, ...]
    default_conversation_id: str
    bind_host: str
    port: int
    bearer_env: str
    cert_env: str
    key_env: str

    @property
    def conversation_ids(self) -> frozenset[str]:
        return frozenset(item.conversation_id for item in self.conversations)


def _conversation(value: object, index: int) -> ConversationConfig:
    where = f"config.conversations[{index}]"
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    if set(value) != {"conversation_id", "title"}:
        raise ConfigError(f"{where} должен содержать ровно conversation_id и title")
    return ConversationConfig(
        conversation_id=_id(value["conversation_id"], f"{where}.conversation_id"),
        title=_nonempty(value["title"], f"{where}.title"),
    )


def _conversation_list(value: object) -> tuple[ConversationConfig, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError("config.conversations должен быть непустым массивом")
    items = tuple(_conversation(item, index) for index, item in enumerate(value))
    ids = [item.conversation_id for item in items]
    if len(set(ids)) != len(ids):
        raise ConfigError("config.conversations содержит повторяющиеся conversation_id")
    return items


def _bind_host(value: object) -> str:
    bind_host = _nonempty(value, "config.bind_host")
    try:
        IPv4Address(bind_host)
    except AddressValueError as exc:
        raise ConfigError("config.bind_host должен быть IPv4-адресом") from exc
    return bind_host


def _port(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 65535:
        raise ConfigError("config.port должен быть целым числом 0..65535 без bool")
    return value


def parse_config(config: JsonObject) -> GatewayConfig:
    if set(config) != CONFIG_KEYS:
        raise ConfigError(
            f"config должен содержать ровно ключи {', '.join(sorted(CONFIG_KEYS))}"
        )
    server_id = _id(config["server_id"], "config.server_id")
    items = _conversation_list(config["conversations"])
    default_conversation_id = _id(
        config["default_conversation_id"], "config.default_conversation_id"
    )
    if default_conversation_id not in {item.conversation_id for item in items}:
        raise ConfigError("config.default_conversation_id не входит в conversations")
    return GatewayConfig(
        server_id=server_id,
        conversations=items,
        default_conversation_id=default_conversation_id,
        bind_host=_bind_host(config["bind_host"]),
        port=_port(config["port"]),
        bearer_env=_nonempty(config["bearer_env"], "config.bearer_env"),
        cert_env=_nonempty(config["cert_env"], "config.cert_env"),
        key_env=_nonempty(config["key_env"], "config.key_env"),
    )


def read_secret_env(
    config: GatewayConfig | UiGatewayConfig, environ: dict[str, str]
) -> tuple[str, str, str]:

    missing = [
        name
        for name in (config.bearer_env, config.cert_env, config.key_env)
        if not environ.get(name)
    ]
    if missing:
        raise ConfigError(f"env не заданы: {', '.join(sorted(missing))}")
    return (
        cast(str, environ[config.bearer_env]),
        cast(str, environ[config.cert_env]),
        cast(str, environ[config.key_env]),
    )


UI_CONFIG_KEYS = frozenset(
    {"server_id_env", "bind_host", "port", "bearer_env", "cert_env", "key_env"}
)
UI_TEXT_CONFIG_KEYS = UI_CONFIG_KEYS | {"conversations", "default_conversation_id"}


@dataclass(frozen=True)
class UiGatewayConfig:
    server_id_env: str
    bind_host: str
    port: int
    bearer_env: str
    cert_env: str
    key_env: str


@dataclass(frozen=True)
class UiTextGatewayConfig(UiGatewayConfig):
    conversations: tuple[ConversationConfig, ...]
    default_conversation_id: str


@dataclass(frozen=True)
class UiTextCabinetGatewayConfig(UiTextGatewayConfig):
    connection_dir_env: str
    credential_instance_id: str


@dataclass(frozen=True)
class UiTextPersonalGatewayConfig(UiTextGatewayConfig):
    gitlab_connection_dir_env: str | None = None
    jira_connection_dir_env: str | None = None
    confluence_connection_dir_env: str | None = None
    voice_connection_dir_env: str | None = None
    sentry_connection_dir_env: str | None = None
    mail_calendar_connection_dir_env: str | None = None
    telegram_connection_dir_env: str | None = None


def _ui_base(config: JsonObject) -> UiGatewayConfig:
    return UiGatewayConfig(
        server_id_env=_nonempty(config["server_id_env"], "config.server_id_env"),
        bind_host=_bind_host(config["bind_host"]),
        port=_port(config["port"]),
        bearer_env=_nonempty(config["bearer_env"], "config.bearer_env"),
        cert_env=_nonempty(config["cert_env"], "config.cert_env"),
        key_env=_nonempty(config["key_env"], "config.key_env"),
    )


def parse_ui_config(config: JsonObject) -> UiGatewayConfig:
    if set(config) != UI_CONFIG_KEYS:
        raise ConfigError(
            f"config должен содержать ровно ключи {', '.join(sorted(UI_CONFIG_KEYS))}"
        )
    return _ui_base(config)


def parse_ui_text_config(config: JsonObject) -> UiTextGatewayConfig:
    if set(config) != UI_TEXT_CONFIG_KEYS:
        raise ConfigError(
            "config должен содержать ровно ключи "
            f"{', '.join(sorted(UI_TEXT_CONFIG_KEYS))}"
        )
    items = _conversation_list(config["conversations"])
    default_conversation_id = _id(
        config["default_conversation_id"], "config.default_conversation_id"
    )
    if default_conversation_id not in {item.conversation_id for item in items}:
        raise ConfigError("config.default_conversation_id не входит в conversations")
    base = _ui_base(config)
    return UiTextGatewayConfig(
        server_id_env=base.server_id_env,
        bind_host=base.bind_host,
        port=base.port,
        bearer_env=base.bearer_env,
        cert_env=base.cert_env,
        key_env=base.key_env,
        conversations=items,
        default_conversation_id=default_conversation_id,
    )


def parse_ui_text_cabinet_config(config: JsonObject) -> UiTextCabinetGatewayConfig:
    extra = {"connection_dir_env", "credential_instance_id"}
    if set(config) != UI_TEXT_CONFIG_KEYS | extra:
        raise ConfigError("Некорректные поля config gateway кабинета")
    base = parse_ui_text_config(
        {key: value for key, value in config.items() if key not in extra}
    )
    connection_dir_env = _nonempty(
        config["connection_dir_env"], "config.connection_dir_env"
    )
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", connection_dir_env) is None:
        raise ConfigError("connection_dir_env должен быть именем переменной окружения")
    return UiTextCabinetGatewayConfig(
        server_id_env=base.server_id_env,
        bind_host=base.bind_host,
        port=base.port,
        bearer_env=base.bearer_env,
        cert_env=base.cert_env,
        key_env=base.key_env,
        conversations=base.conversations,
        default_conversation_id=base.default_conversation_id,
        connection_dir_env=connection_dir_env,
        credential_instance_id=_id(
            config["credential_instance_id"], "config.credential_instance_id"
        ),
    )


def _optional_env_name(value: object, where: str) -> str | None:
    if value is None:
        return None
    name = _nonempty(value, where)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name) is None:
        raise ConfigError(f"{where} должен быть именем переменной окружения")
    return name


def parse_ui_text_personal_config(
    config: JsonObject,
) -> UiTextPersonalGatewayConfig:
    optional = {
        "gitlab_connection_dir_env",
        "jira_connection_dir_env",
        "confluence_connection_dir_env",
        "voice_connection_dir_env",
        "sentry_connection_dir_env",
        "mail_calendar_connection_dir_env",
        "telegram_connection_dir_env",
    }
    unknown = set(config) - (UI_TEXT_CONFIG_KEYS | optional)
    if unknown or not UI_TEXT_CONFIG_KEYS.issubset(config):
        raise ConfigError("Некорректные поля config gateway личного помощника")
    base = parse_ui_text_config(
        {key: value for key, value in config.items() if key not in optional}
    )
    return UiTextPersonalGatewayConfig(
        server_id_env=base.server_id_env,
        bind_host=base.bind_host,
        port=base.port,
        bearer_env=base.bearer_env,
        cert_env=base.cert_env,
        key_env=base.key_env,
        conversations=base.conversations,
        default_conversation_id=base.default_conversation_id,
        gitlab_connection_dir_env=_optional_env_name(
            config.get("gitlab_connection_dir_env"),
            "config.gitlab_connection_dir_env",
        ),
        jira_connection_dir_env=_optional_env_name(
            config.get("jira_connection_dir_env"),
            "config.jira_connection_dir_env",
        ),
        confluence_connection_dir_env=_optional_env_name(
            config.get("confluence_connection_dir_env"),
            "config.confluence_connection_dir_env",
        ),
        voice_connection_dir_env=_optional_env_name(
            config.get("voice_connection_dir_env"),
            "config.voice_connection_dir_env",
        ),
        sentry_connection_dir_env=_optional_env_name(
            config.get("sentry_connection_dir_env"),
            "config.sentry_connection_dir_env",
        ),
        mail_calendar_connection_dir_env=_optional_env_name(
            config.get("mail_calendar_connection_dir_env"),
            "config.mail_calendar_connection_dir_env",
        ),
        telegram_connection_dir_env=_optional_env_name(
            config.get("telegram_connection_dir_env"),
            "config.telegram_connection_dir_env",
        ),
    )


def read_server_id(config: UiGatewayConfig, environ: dict[str, str]) -> str:

    value = environ.get(config.server_id_env)
    if not value:
        raise ConfigError(f"env не задан: {config.server_id_env}")
    return _id(value, f"env {config.server_id_env}")


def is_id(value: object) -> bool:
    return isinstance(value, str) and _ID_PATTERN.fullmatch(value) is not None
