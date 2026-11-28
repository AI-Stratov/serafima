from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from dependency_injector import containers, providers

from infrastructure.config import AppSettings
from infrastructure.web.config import MetricsSettings, WebSettings

from .services import ServiceContainer


class Container(containers.DeclarativeContainer):
    app_settings = providers.Dependency(instance_of=AppSettings)
    web_settings = providers.Dependency(instance_of=WebSettings)
    metrics_settings = providers.Dependency(instance_of=MetricsSettings)

    services = providers.Container(
        ServiceContainer,
        app_settings=app_settings,
        metrics_settings=metrics_settings,
    )


def init_container(
    app_settings: AppSettings,
    web_settings: WebSettings,
    metrics_settings: MetricsSettings,
) -> Container:
    return Container(
        app_settings=providers.Object(app_settings),
        web_settings=providers.Object(web_settings),
        metrics_settings=providers.Object(metrics_settings),
    )


@asynccontextmanager
async def container_resources(container: Container) -> AsyncIterator[Container]:
    container.init_resources()
    try:
        yield container
    finally:
        container.shutdown_resources()
