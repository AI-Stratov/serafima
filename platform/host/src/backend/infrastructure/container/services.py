from dependency_injector import containers, providers

from infrastructure.config import AppSettings
from infrastructure.web.config import MetricsSettings
from infrastructure.web.metrics.http_metrics_service import HttpMetricsService
from infrastructure.web.metrics.registry import create_prometheus_registry


class ServiceContainer(containers.DeclarativeContainer):
    app_settings = providers.Dependency(instance_of=AppSettings)
    metrics_settings = providers.Dependency(instance_of=MetricsSettings)

    prometheus_registry = providers.Singleton(create_prometheus_registry)
    http_metrics_service = providers.Singleton(
        HttpMetricsService,
        environment=app_settings.provided.APP_ENVIRONMENT,
        hostname=metrics_settings.provided.HOSTNAME,
        process_id=metrics_settings.provided.PROCESS_ID,
        registry=prometheus_registry,
    )
