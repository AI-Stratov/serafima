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
HOST_BACKEND = ROOT.parent / "platform" / "host" / "src" / "backend"
for candidate in (ROOT, HOST_BACKEND):
    text = str(candidate)
    if candidate.is_dir() and text not in sys.path:
        sys.path.insert(0, text)

from serafima_plugin_api import ConfigError, JsonObject  # noqa: E402
from serafima_plugin_sdk.fs_security import (  # noqa: E402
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
from settings import SerafimaSettings, load_settings  # noqa: E402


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


def _model_provider(settings: SerafimaSettings | None = None) -> Provider:
    resolved = load_settings() if settings is None else settings
    endpoint = resolved.resolve_model_endpoint()
    alias = resolved.resolve_model_alias()
    credential_env = resolved.resolve_credential_env(os.environ)
    embeddings_url = resolved.embedding_endpoint_url.strip() or None
    embedding_model = resolved.embedding_model.strip() or None
    ca_file = resolved.model_ca_file or None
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
            "read_idle_timeout_seconds": (
                float(resolved.model_read_idle_timeout_seconds)
                if resolved.model_read_idle_timeout_seconds is not None
                else (
                    max(180.0, float(resolved.model_request_deadline_seconds or 900.0))
                    if not resolved.model_stream
                    else 180.0
                )
            ),
            "request_deadline_seconds": resolved.model_request_deadline_seconds,
            "max_concurrent_requests": 2,
            "max_request_bytes": 1048576,
            "max_response_bytes": 4194304,
            "reasoning_echo": resolved.a1_reasoning_echo,
            "reasoning_wire_field": resolved.a1_reasoning_wire_field,
            "include_stream_usage": resolved.model_stream,
            "stream": resolved.model_stream,
            "max_retries": resolved.model_max_retries,
            "temperature": resolved.model_temperature,
        },
    )


async def _serve() -> int:
    overlay_module = load_overlay_module(os.environ.get("SERAFIMA_OVERLAY_MODULE", ""))
    apply_overlay_defaults(overlay_module)

    settings = load_settings()
    os.environ.setdefault("SERAFIMA_HOST_TRACE_PAYLOADS", settings.host_trace_payloads)
    settings.apply_secret_files()
    data_dir = settings.resolve_data_dir()
    knowledge_dir = settings.resolve_knowledge_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    seed_overlay_knowledge(overlay_module, knowledge_dir)

    gitlab_dir = ensure_protected_dir(settings.gitlab_connection_dir)
    jira_dir = ensure_protected_dir(settings.jira_connection_dir)
    confluence_dir = ensure_protected_dir(settings.confluence_connection_dir)
    voice_dir = ensure_protected_dir(settings.voice_connection_dir)
    sentry_dir = ensure_protected_dir(settings.sentry_connection_dir)
    mail_calendar_dir = ensure_protected_dir(settings.mail_calendar_connection_dir)
    telegram_dir = ensure_protected_dir(settings.telegram_connection_dir)

    bind_host = settings.gateway_bind_host
    port = settings.gateway_port
    cert_env = settings.cert_env
    key_env = settings.key_env
    stackchan_port = settings.stackchan_port
    stackchan_bearer_env = settings.stackchan_bearer_env
    stackchan_bearer = os.environ.get(stackchan_bearer_env, "").strip()
    stt_url = settings.stt_url.strip() or None
    voice_bridge_config: dict[str, object] = {
        "ws_enabled": stackchan_port > 0 and bool(stackchan_bearer),
        "bind_host": settings.stackchan_bind_host.strip() or bind_host,
        "port": stackchan_port,
        "bearer_env": stackchan_bearer_env,
        "cert_env": cert_env,
        "key_env": key_env,
        "stt_url": stt_url,
        "stt_token_env": settings.stt_token_env,
        "stt_model": settings.stt_model,
        **(
            {"connection_dir_env": "SERAFIMA_VOICE_CONNECTION_DIR"}
            if voice_dir is not None
            else {}
        ),
    }

    gitlab_base_url = settings.gitlab_base_url.strip()
    if gitlab_dir is not None:
        gitlab_config: dict[str, object] | None = {
            "connection_dir_env": "SERAFIMA_GITLAB_CONNECTION_DIR"
        }
    elif gitlab_base_url:
        gitlab_config = {
            "base_url": gitlab_base_url,
            "credential_env": settings.gitlab_credential_env,
        }
    else:
        gitlab_config = None

    jira_base_url = settings.jira_base_url.strip()
    if jira_dir is not None:
        jira_config: dict[str, object] | None = {
            "connection_dir_env": "SERAFIMA_JIRA_CONNECTION_DIR"
        }
    elif jira_base_url:
        jira_config = {
            "base_url": jira_base_url,
            "token_env": settings.jira_token_env,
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

    mcp_servers: list[JsonObject] | None = settings.parse_mcp_servers()
    agent_engine = settings.agent_engine
    mem_dist, mem_factory = settings.resolve_memory_engine()
    memory_engine_name = settings.memory_engine.strip() or "fts"
    memory_engine_provider = (
        Provider(mem_dist, mem_factory, {}) if memory_engine_name != "fts" else None
    )
    router_gate_mode = (
        settings.a4_gate_mode
        if settings.a4_gate_mode in ("taint_only", "off")
        else "intent_ledger"
    )

    raw_profile = build_personal_assistant_profile(
        model=_model_provider(settings),
        agent_engine=agent_engine,
        agent_limits={
            "max_model_calls": settings.agent_max_model_calls,
            "max_tool_calls": settings.agent_max_tool_calls,
            "max_output_tokens": settings.model_max_output_tokens,
        },
        memory_engine_config={"preserve_conflict_pairs": settings.a5_conflict_pairs},
        memory_engine_provider=memory_engine_provider,
        gitlab_config=gitlab_config,
        jira_config=jira_config,
        confluence_config=confluence_config,
        voice_bridge_config=voice_bridge_config,
        sentry_config=sentry_config,
        mail_calendar_config=mail_calendar_config,
        telegram_config=telegram_config,
        mcp_servers=mcp_servers,
        tools_router_options={
            "gate_mode": router_gate_mode,
            "idempotency_guard": settings.a2_idempotency_guard,
            "microcompact": settings.a3_microcompact,
        },
        verify_citations=settings.a6_verify_citations,
        extra_plugins=extra_plugins,
        gateway_config=build_ui_gateway_config(
            server_id_env=settings.server_id_env,
            bind_host=bind_host,
            port=port,
            bearer_env=settings.bearer_env,
            cert_env=cert_env,
            key_env=key_env,
        ),
        company_context_config={"knowledge_dir": str(knowledge_dir)},
    )
    profile = build_profile(raw_profile)
    runtime = Runtime(
        profile=profile,
        data_dir=data_dir,
        trace_db_path=settings.resolve_trace_db_path(data_dir),
    )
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
