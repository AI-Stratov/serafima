from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from starlette.responses import RedirectResponse

from infrastructure.bootstrap import (
    runtime_resource,
    sentry_resource,
    shell_bootstrap,
)
from infrastructure.config import AppSettings
from infrastructure.container import container_resources, init_container
from infrastructure.web.api.api_v1.api import api_router
from infrastructure.web.config import MetricsSettings, WebSettings


@asynccontextmanager
async def lifespan(app: FastAPI):
    app_settings: AppSettings = app.state.container.app_settings()
    async with shell_bootstrap(
        app,
        [
            sentry_resource(app_settings),
            container_resources(app.state.container),
            runtime_resource(app, app_settings),
        ],
    ):
        yield


def create_app(app_settings: AppSettings | None = None) -> FastAPI:
    app_settings = (
        app_settings if app_settings is not None else AppSettings(_env_file=None)
    )
    web_settings = WebSettings(_env_file=None)
    metrics_settings = MetricsSettings(_env_file=None)

    container = init_container(app_settings, web_settings, metrics_settings)

    app = FastAPI(
        title=app_settings.PROJECT_NAME,
        openapi_url=f"{web_settings.API_V1_STR}/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    app.state.ready = False
    app.state.runtime = None

    app.include_router(api_router, prefix=web_settings.API_V1_STR)

    http_metrics_service = container.services.http_metrics_service()
    http_metrics_service.add_metric_middleware(app)
    app.state.prometheus_registry = http_metrics_service.registry

    app.add_middleware(
        CORSMiddleware,
        allow_origins=web_settings.APP_CORS_ALLOW_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return RedirectResponse(url="/docs")

    return app
