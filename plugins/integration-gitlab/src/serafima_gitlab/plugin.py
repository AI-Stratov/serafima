from __future__ import annotations

import asyncio

from typing import cast

from serafima_plugin_api import (
    CallContext,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import (
    Caller,
    ModelClient,
    load_contributions,
)
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from .application.review import ReviewService
from .application.agent_analysis import AgentAnalysisPort
from .application.snapshot import SnapshotService
from .config import GitLabConfig, parse_config
from .domain.ports import SnapshotError
from .infrastructure.reader import GitLabSnapshotReader
from .infrastructure.reports import ReportStore

TOOL_NAME = "gitlab_mr_analyze"
TOOL_SPEC: JsonObject = {
    "name": TOOL_NAME,
    "description": "Проанализировать конкретную ревизию merge request GitLab и сохранить проверенный отчёт с ограничениями покрытия",
    "input_schema": {
        "type": "object",
        "properties": {"url": {"type": "string", "minLength": 1, "maxLength": 8192}},
        "required": ["url"],
        "additionalProperties": False,
    },
}
_MESSAGES = {
    "not_configured": "GitLab пока не подключён",
    "invalid_credential": "Некорректный формат ключа GitLab",
    "credential_unavailable": "Не удалось прочитать ключ GitLab",
    "unauthorized": "GitLab не принял ключ доступа",
    "access_denied": "Нет доступа к запрошенным данным GitLab",
    "not_found": "Запрошенные данные GitLab не найдены",
    "rate_limited": "GitLab временно ограничил число запросов",
    "bad_mr_url": "Нужна ссылка на merge request настроенного GitLab",
    "revision_preparing": "GitLab ещё готовит ревизию merge request; повторите позже",
    "gitlab_timeout": "Не удалось закончить запрос GitLab за отведённое время",
    "snapshot_too_large": "Данные merge request превышают допустимый размер одного анализа",
    "snapshot_storage_error": "Не удалось сохранить исходные данные merge request",
}


def _service_error(error: SnapshotError) -> ServiceError:
    return ServiceError(
        error.code,
        _MESSAGES.get(error.code, "Не удалось получить достоверные данные GitLab"),
        {},
    )


def _url(payload: JsonObject) -> str:
    if not isinstance(payload, dict) or set(payload) != {"url"}:
        raise ServiceError("bad_request", "Ожидается единственное поле url", {})
    value = payload["url"]
    if not isinstance(value, str) or not value or len(value) > 8192:
        raise ServiceError(
            "bad_request", "url должен быть непустой ссылкой на merge request", {}
        )
    return value


class GitLabPlugin:
    api_version = "0.1"
    plugin_id = "integration.gitlab"
    requires = {
        "analysis_model": "model.complete.v0",
        "review_model": "model.complete.v0",
    }

    def __init__(
        self,
        config: GitLabConfig,
        env: PluginEnv,
        contributions: tuple,
        *,
        analysis_agent: Caller | None = None,
    ) -> None:
        self._config = config
        self._reader = GitLabSnapshotReader(config, env.state_dir)
        self._snapshot = SnapshotService(self._reader, config.review_deadline_seconds)

        def model(alias: str) -> ModelClient:
            async def call(
                payload: JsonObject, context: CallContext | None
            ) -> JsonObject:
                return await env.call(alias, payload, context)

            return ModelClient(call)

        if analysis_agent is not None:
            self.requires = {
                "analysis_agent": "agent.analyze.v1",
                "review_model": "model.complete.v0",
            }
        self._review = ReviewService(
            self._reader,
            (
                AgentAnalysisPort(analysis_agent, config.max_output_tokens)
                if analysis_agent is not None
                else model("analysis_model")
            ),
            model("review_model"),
            ReportStore(env.state_dir),
            config,
        )
        self.contributions = contributions
        self.provides = {
            "gitlab.connection.check.v0": self.check_connection,
            "gitlab.mr.snapshot.v0": self.snapshot,
            "gitlab.mr.review.v0": self.review,
            "tools.list.v1": self.list,
            "tools.call.v1": self.call,
        }

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        await self._reader.close()

    async def check_connection(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError(
                "bad_request", "Проверка подключения принимает пустой объект", {}
            )
        try:
            async with asyncio.timeout(self._config.review_deadline_seconds):
                return await self._reader.check_connection()
        except TimeoutError as exc:
            raise _service_error(SnapshotError("gitlab_timeout")) from exc
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    async def snapshot(self, payload: JsonObject, context: CallContext) -> JsonObject:
        url = _url(payload)
        try:
            return await self._snapshot.collect(url)
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    async def review(self, payload: JsonObject, context: CallContext) -> JsonObject:
        url = _url(payload)
        try:
            return await self._review.analyze(url, context)
        except SnapshotError as exc:
            raise _service_error(exc) from exc

    def _tools_router(self) -> ToolProviderRouter:
        router = getattr(self, "_cached_tools_router", None)
        if router is None:
            router = ToolProviderRouter(
                (TOOL_SPEC,),
                {
                    TOOL_NAME: lambda args, ctx: self.review(
                        args, cast(CallContext, ctx)
                    )
                },
            )
            self._cached_tools_router = router
        return router

    async def list(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return await self._tools_router().list(payload, context)

    async def call(self, payload: JsonObject, context: CallContext) -> JsonObject:
        return await self._tools_router().call(payload, context)


def create(config: JsonObject, env: PluginEnv) -> GitLabPlugin:
    return GitLabPlugin(
        parse_config(config),
        env,
        load_contributions(
            "serafima_gitlab", "resources/contributions.toml", owner=env.artifact
        ),
    )


def create_with_agent_analysis(config: JsonObject, env: PluginEnv) -> GitLabPlugin:
    async def invoke(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await env.call("analysis_agent", payload, context)

    return GitLabPlugin(
        parse_config(config),
        env,
        load_contributions(
            "serafima_gitlab", "resources/contributions.toml", owner=env.artifact
        ),
        analysis_agent=invoke,
    )


def create_managed(config: JsonObject, env: PluginEnv) -> GitLabPlugin:
    from .managed import create_managed as build

    return build(config, env)
