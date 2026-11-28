from fastapi import FastAPI
from prometheus_client import CollectorRegistry


class HttpMetricsService:
    def __init__(
        self,
        environment: str,
        hostname: str,
        process_id: int,
        registry: CollectorRegistry,
    ) -> None:
        self.environment = environment
        self.hostname = hostname
        self.process_id = str(process_id)
        self.registry = registry
        self.instrumentator = self._create_instrumentator()

    def _create_instrumentator(self):
        from prometheus_fastapi_instrumentator import Instrumentator, metrics

        instrumentator = Instrumentator(
            should_group_status_codes=True,
            should_group_untemplated=True,
            registry=self.registry,
        )
        instrumentator.add(
            metrics.default(
                registry=self.registry,
                custom_labels={
                    "pod": self.hostname,
                    "pid": self.process_id,
                    "env": self.environment,
                },
            )
        )
        return instrumentator

    def add_metric_middleware(self, app: FastAPI) -> None:
        self.instrumentator.instrument(app)
