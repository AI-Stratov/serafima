from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path

import sentry_sdk
from fastapi import FastAPI
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from serafima_plugin_api import ConfigError

from infrastructure.container.runtime import Runtime
from infrastructure.config import AppSettings
from infrastructure.runtime.loader import parse_artifact_manifest
from infrastructure.runtime.profile import load_profile_file


@asynccontextmanager
async def sentry_resource(settings: AppSettings) -> AsyncIterator[None]:
    if not settings.SENTRY_DSN:
        yield
        return

    guard = sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.APP_ENVIRONMENT,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        send_default_pii=settings.SENTRY_SEND_DEFAULT_PII,
        integrations=[
            StarletteIntegration(
                transaction_style="endpoint",
            ),
            FastApiIntegration(
                transaction_style="endpoint",
            ),
        ],
        trace_propagation_targets=settings.SENTRY_TRACE_PROPAGATION_TARGETS,
    )
    sentry_sdk.utils.MAX_STRING_LENGTH = settings.SENTRY_MAX_STRING_LENGTH  # type: ignore
    try:
        yield
    finally:
        guard.__exit__(None, None, None)


@asynccontextmanager
async def shell_bootstrap(
    app: FastAPI,
    resources: Sequence[AbstractAsyncContextManager] = (),
) -> AsyncIterator[None]:
    app.state.ready = False
    stack = AsyncExitStack()
    try:
        for resource in resources:
            await stack.enter_async_context(resource)
        app.state.ready = True
        yield
    finally:
        app.state.ready = False
        await stack.aclose()


@asynccontextmanager
async def runtime_resource(
    app: FastAPI, settings: AppSettings
) -> AsyncIterator[Runtime | None]:
    started = getattr(app.state, "runtime_started", None)
    if started is None:
        started = asyncio.get_running_loop().create_future()
        app.state.runtime_started = started
    if not settings.HOST_PROFILE:
        if not started.done():
            started.set_result(None)
        yield None
        return
    if not settings.HOST_DATA_DIR:
        if not started.done():
            started.set_result(None)
        raise ConfigError("HOST_DATA_DIR обязателен при заданном HOST_PROFILE")
    profile = load_profile_file(Path(settings.HOST_PROFILE))
    manifest_raw = None
    if settings.HOST_ARTIFACT_MANIFEST:
        manifest_raw = json.loads(
            Path(settings.HOST_ARTIFACT_MANIFEST).read_text(encoding="utf-8")
        )
    runtime = Runtime(
        profile=profile,
        data_dir=Path(settings.HOST_DATA_DIR),
        artifact_manifest=parse_artifact_manifest(manifest_raw),
    )
    try:
        await runtime.start()
    except BaseException:
        if not started.done():
            started.set_result(None)
        if runtime.cleanup_pending:
            app.state.startup_cleanup = runtime
            raise RuntimeError("startup_cleanup_pending") from None
        raise
    app.state.runtime = runtime
    if not started.done():
        started.set_result(runtime)
    try:
        yield runtime
    finally:
        app.state.runtime = None
        try:
            await runtime.stop()
        finally:
            if runtime.cleanup_pending:
                app.state.shutdown_cleanup = runtime
