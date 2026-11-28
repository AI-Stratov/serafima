from prometheus_client import CollectorRegistry


def create_prometheus_registry() -> CollectorRegistry:
    return CollectorRegistry()
