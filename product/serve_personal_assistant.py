#!/usr/bin/env python3
"""Production entrypoint for personal Serafima Host service."""

from __future__ import annotations

import asyncio
import importlib
import os
import shutil
import sys
from collections.abc import Mapping, MutableMapping, Sequence
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent
BACKEND_CANDIDATES = (
    ROOT / "src" / "backend",
    ROOT.parent / "platform" / "host" / "src" / "backend",
)
for candidate in (ROOT, *BACKEND_CANDIDATES):
    text = str(candidate)
    if candidate.is_dir() and text not in sys.path:
        sys.path.insert(0, text)

from serafima_plugin_api import ConfigError  # noqa: E402
from serafima_plugin_sdk.fs_security import (  # noqa: E402
    default_data_dir,
    default_knowledge_dir,
    install_shutdown_handlers,
)

from composition._types import (  # noqa: E402
    Provider,
    build_ui_gateway_config,
    ensure_protected_dir,
)
from composition.personal_assistant import (  # noqa: E402
    ExtraPlugin,
    build_personal_assistant_profile,
    parse_extra_plugin,
)
from infrastructure.container.runtime import Runtime  # noqa: E402
from infrastructure.runtime.profile import build_profile  # noqa: E402


def load_overlay_module(module_name: str | None = None) -> ModuleType | None:
    resolved = (
        module_name
        if module_name is not None
        else os.environ.get("SERAFIMA_OVERLAY_MODULE", "")
    ).strip()
    if not resolved:
        return None
    return importlib.import_module(resolved)


def apply_overlay_defaults(
    overlay_module: ModuleType | None,
    env: MutableMapping[str, str] | None = None,
) -> dict[str, str]:
    if overlay_module is None:
        return {}
    getter = getattr(overlay_module, "get_overlay_defaults", None)
    if getter is None:
        return {}
    raw_defaults = getter()
    if not isinstance(raw_defaults, Mapping):
        raise ConfigError("get_overlay_defaults() должен возвращать Mapping[str, str]")
    target_env = os.environ if env is None else env
    applied: dict[str, str] = {}
    for key, value in raw_defaults.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ConfigError("get_overlay_defaults() должен содержать пары str -> str")
        if not target_env.get(key, "").strip():
            target_env[key] = value
            applied[key] = value
    return applied


def seed_overlay_knowledge(
    overlay_module: ModuleType | None,
    knowledge_dir: Path,
) -> list[Path]:
    if overlay_module is None:
        return []
    getter = getattr(overlay_module, "get_overlay_knowledge_dir", None)
    if getter is None:
        return []
    raw_dir = getter()
    if raw_dir is None:
        return []
    source_root = Path(raw_dir).resolve()
    if not source_root.is_dir():
        return []
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for src_path in sorted(source_root.rglob("*")):
        if not src_path.is_file():
            continue
        rel = src_path.relative_to(source_root)
        dest_path = knowledge_dir / rel
        if dest_path.exists():
            continue
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dest_path)
        copied.append(dest_path)
    return copied


def collect_overlay_plugins(
    overlay_module: ModuleType | None,
) -> list[ExtraPlugin]:
    if overlay_module is None:
        return []
    getter = getattr(overlay_module, "get_overlay_plugins", None)
    if getter is None:
        return []
    raw_plugins = getter()
    if raw_plugins is None:
        return []
    if not isinstance(raw_plugins, Sequence) or isinstance(raw_plugins, (str, bytes)):
        raise ConfigError(
            "get_overlay_plugins() должен возвращать последовательность плагинов"
        )
    return [parse_extra_plugin(item) for item in raw_plugins]


def _read_release_label() -> str:
    release_file = Path("/opt/serafima-personal/RELEASE")
    for candidate in (release_file, ROOT / "VERSION"):
        try:
            text = candidate.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return text
    return "0.0.0-dev"


def _read_secret_file_into_env(file_var: str, target_var: str) -> None:
    if os.environ.get(target_var):
        return
    path_raw = os.environ.get(file_var, "").strip()
    if not path_raw:
        return
    os.environ[target_var] = Path(path_raw).read_text(encoding="utf-8").strip()


def _model_provider() -> Provider:
    endpoint = (
        os.environ.get("SERAFIMA_MODEL_ENDPOINT_URL", "").strip()
        or os.environ.get("SERAFIMA_MODEL_BASE_URL", "").strip()
        or os.environ.get("OPENAI_BASE_URL", "").strip()
    )
    if not endpoint:
        raise ConfigError(
            "Не задан endpoint модели: укажите SERAFIMA_MODEL_ENDPOINT_URL "
            "(или подключите overlay-модуль через SERAFIMA_OVERLAY_MODULE)"
        )
    alias = (
        os.environ.get("SERAFIMA_MODEL_NAME", "").strip()
        or os.environ.get("SERAFIMA_MODEL_ALIAS", "").strip()
        or os.environ.get("OPENAI_MODEL", "").strip()
        or "local-model"
    )
    explicit_cred_env = os.environ.get("SERAFIMA_MODEL_CREDENTIAL_ENV", "").strip()
    if explicit_cred_env:
        credential_env: str | None = explicit_cred_env
    else:
        credential_env = next(
            (
                name
                for name in (
                    "SERAFIMA_MODEL_API_KEY",
                    "OPENAI_API_KEY",
                    "SERAFIMA_MODEL_GLM_CREDENTIAL",
                )
                if os.environ.get(name, "").strip()
            ),
            None,
        )
    embeddings_url = (
        os.environ.get("SERAFIMA_EMBEDDING_ENDPOINT_URL", "").strip() or None
    )
    embedding_model = os.environ.get("SERAFIMA_EMBEDDING_MODEL", "").strip() or None
    ca_file = os.environ.get("SERAFIMA_MODEL_CA_FILE") or None
    return Provider(
        "serafima-model-openai-compat",
        "serafima_model_openai_compat.plugin:create",
        {
            "endpoint_url": endpoint,
            "model_alias": alias,
            "credential_env": credential_env,
            "embeddings_url": embeddings_url,
            "embedding_model": embedding_model,
            "ca_file": ca_file,
            "connect_timeout_seconds": 15.0,
            "read_idle_timeout_seconds": 120.0,
            "request_deadline_seconds": 180.0,
            "max_concurrent_requests": 2,
            "max_request_bytes": 1048576,
            "max_response_bytes": 4194304,
        },
    )


async def _serve() -> int:
    overlay_module = load_overlay_module()
    apply_overlay_defaults(overlay_module)

    os.environ.setdefault("SERAFIMA_HOST_TRACE_PAYLOADS", "0")
    _read_secret_file_into_env("SERAFIMA_MODEL_KEY_FILE", "SERAFIMA_MODEL_API_KEY")
    _read_secret_file_into_env(
        "SERAFIMA_MODEL_KEY_FILE", "SERAFIMA_MODEL_GLM_CREDENTIAL"
    )
    _read_secret_file_into_env("SERAFIMA_BEARER_FILE", "SERAFIMA_NEXT_BEARER")
    _read_secret_file_into_env(
        "SERAFIMA_STACKCHAN_BEARER_FILE", "SERAFIMA_STACKCHAN_BEARER"
    )
    _read_secret_file_into_env("SERAFIMA_STT_KEY_FILE", "SERAFIMA_STT_TOKEN")

    data_dir_raw = os.environ.get("SERAFIMA_DATA_DIR", "").strip()
    knowledge_dir_raw = os.environ.get("SERAFIMA_KNOWLEDGE_DIR", "").strip()
    data_dir = (Path(data_dir_raw) if data_dir_raw else default_data_dir()).resolve()
    knowledge_dir = (
        Path(knowledge_dir_raw) if knowledge_dir_raw else default_knowledge_dir()
    ).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    seed_overlay_knowledge(overlay_module, knowledge_dir)

    gitlab_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_GITLAB_CONNECTION_DIR", "")
    )
    jira_dir = ensure_protected_dir(os.environ.get("SERAFIMA_JIRA_CONNECTION_DIR", ""))
    confluence_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_CONFLUENCE_CONNECTION_DIR", "")
    )
    voice_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_VOICE_CONNECTION_DIR", "")
    )
    sentry_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_SENTRY_CONNECTION_DIR", "")
    )
    mail_calendar_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_MAIL_CALENDAR_CONNECTION_DIR", "")
    )
    telegram_dir = ensure_protected_dir(
        os.environ.get("SERAFIMA_TELEGRAM_CONNECTION_DIR", "")
    )

    bind_host = os.environ.get("SERAFIMA_GATEWAY_BIND_HOST", "0.0.0.0")
    port = int(os.environ.get("SERAFIMA_GATEWAY_PORT", "8787"))
    cert_env = os.environ.get("SERAFIMA_CERT_ENV", "SERAFIMA_NEXT_TLS_CERT")
    key_env = os.environ.get("SERAFIMA_KEY_ENV", "SERAFIMA_NEXT_TLS_KEY")
    stackchan_port = int(os.environ.get("SERAFIMA_STACKCHAN_PORT", "0"))
    stackchan_bearer_env = os.environ.get(
        "SERAFIMA_STACKCHAN_BEARER_ENV", "SERAFIMA_STACKCHAN_BEARER"
    )
    stackchan_bearer = os.environ.get(stackchan_bearer_env, "").strip()
    stt_url = os.environ.get("SERAFIMA_STT_URL", "").strip() or None
    voice_bridge_config: dict[str, object] = {
        "ws_enabled": stackchan_port > 0 and bool(stackchan_bearer),
        "bind_host": os.environ.get("SERAFIMA_STACKCHAN_BIND_HOST", bind_host),
        "port": stackchan_port,
        "bearer_env": stackchan_bearer_env,
        "cert_env": cert_env,
        "key_env": key_env,
        "stt_url": stt_url,
        "stt_token_env": os.environ.get("SERAFIMA_STT_TOKEN_ENV", "SERAFIMA_STT_TOKEN"),
        "stt_model": os.environ.get("SERAFIMA_STT_MODEL", "whisper-1"),
        **(
            {"connection_dir_env": "SERAFIMA_VOICE_CONNECTION_DIR"}
            if voice_dir is not None
            else {}
        ),
    }

    gitlab_base_url = os.environ.get("SERAFIMA_GITLAB_BASE_URL", "").strip()
    if gitlab_dir is not None:
        gitlab_config: dict[str, object] | None = {
            "connection_dir_env": "SERAFIMA_GITLAB_CONNECTION_DIR"
        }
    elif gitlab_base_url:
        gitlab_config = {
            "base_url": gitlab_base_url,
            "credential_env": os.environ.get(
                "SERAFIMA_GITLAB_CREDENTIAL_ENV", "SERAFIMA_GITLAB_TOKEN"
            ),
        }
    else:
        gitlab_config = None

    jira_base_url = os.environ.get("SERAFIMA_JIRA_BASE_URL", "").strip()
    if jira_dir is not None:
        jira_config: dict[str, object] | None = {
            "connection_dir_env": "SERAFIMA_JIRA_CONNECTION_DIR"
        }
    elif jira_base_url:
        jira_config = {
            "base_url": jira_base_url,
            "token_env": os.environ.get(
                "SERAFIMA_JIRA_TOKEN_ENV", "SERAFIMA_JIRA_TOKEN"
            ),
        }
    else:
        jira_config = None

    confluence_config: dict[str, object] | None = (
        {"connection_dir_env": "SERAFIMA_CONFLUENCE_CONNECTION_DIR"}
        if confluence_dir is not None
        else None
    )
    sentry_config: dict[str, object] | None = (
        {"connection_dir_env": "SERAFIMA_SENTRY_CONNECTION_DIR"}
        if sentry_dir is not None
        else None
    )
    mail_calendar_config: dict[str, object] | None = (
        {"connection_dir_env": "SERAFIMA_MAIL_CALENDAR_CONNECTION_DIR"}
        if mail_calendar_dir is not None
        else None
    )
    telegram_config: dict[str, object] | None = (
        {"connection_dir_env": "SERAFIMA_TELEGRAM_CONNECTION_DIR"}
        if telegram_dir is not None
        else None
    )
    extra_plugins = collect_overlay_plugins(overlay_module)

    agent_engine_raw = (
        os.environ.get("SERAFIMA_AGENT_ENGINE", "basic").strip().lower() or "basic"
    )
    if agent_engine_raw not in ("basic", "langgraph"):
        raise ConfigError("SERAFIMA_AGENT_ENGINE должен быть basic или langgraph")
    agent_engine = agent_engine_raw

    raw_profile = build_personal_assistant_profile(
        model=_model_provider(),
        agent_engine=agent_engine,  # type: ignore[arg-type]
        gitlab_config=gitlab_config,
        jira_config=jira_config,
        confluence_config=confluence_config,
        voice_bridge_config=voice_bridge_config,
        sentry_config=sentry_config,
        mail_calendar_config=mail_calendar_config,
        telegram_config=telegram_config,
        extra_plugins=extra_plugins,
        gateway_config=build_ui_gateway_config(
            server_id_env=os.environ.get(
                "SERAFIMA_SERVER_ID_ENV", "SERAFIMA_NEXT_SERVER_ID"
            ),
            bind_host=bind_host,
            port=port,
            bearer_env=os.environ.get("SERAFIMA_BEARER_ENV", "SERAFIMA_NEXT_BEARER"),
            cert_env=cert_env,
            key_env=key_env,
        ),
        company_context_config={"knowledge_dir": str(knowledge_dir)},
    )
    profile = build_profile(raw_profile)
    runtime = Runtime(profile=profile, data_dir=data_dir)
    await runtime.start()

    stop_event = asyncio.Event()
    install_shutdown_handlers(asyncio.get_running_loop(), stop_event.set)

    try:
        _, _, status, err = await runtime.invoke_root(
            "gateway", "ui.gateway.status.v0", {}
        )
        if err is not None:
            raise RuntimeError(f"gateway failed: {err}")
        version_label = _read_release_label()
        print(
            f"Serafima personal-assistant {version_label} listening on {bind_host}:{status['port']}",
            flush=True,
        )
        stop_task = asyncio.create_task(stop_event.wait())
        fail_task = asyncio.create_task(runtime.wait_failure())
        try:
            done, pending = await asyncio.wait(
                {stop_task, fail_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if fail_task in done and not stop_event.is_set():
                cause = fail_task.result() or runtime.fatal_cause or "runtime failed"
                raise RuntimeError(f"personal-assistant runtime failed: {cause}")
        finally:
            for task in (stop_task, fail_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(stop_task, fail_task, return_exceptions=True)
    finally:
        await runtime.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_serve()))
