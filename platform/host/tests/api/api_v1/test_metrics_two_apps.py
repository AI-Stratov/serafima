from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from infrastructure.web.app import create_app
from tests.api.api_v1.test_health_lifecycle import http_request_samples


def live_route_count(app: FastAPI) -> int:
    return len(
        [r for r in app.routes if getattr(r, "path", None) == "/api/v1/health/live"]
    )


def test_two_apps_isolated_registries_routes_and_counters() -> None:
    app1 = create_app()
    app2 = create_app()
    registry1: CollectorRegistry = app1.state.prometheus_registry
    registry2: CollectorRegistry = app2.state.prometheus_registry

    assert registry1 is not registry2
    assert live_route_count(app1) == 1
    assert live_route_count(app2) == 1

    with TestClient(app1) as client1, TestClient(app2) as client2:
        assert client1.get("/api/v1/health/live").status_code == 200
        assert client2.get("/api/v1/health/live").status_code == 200

        snapshot2 = http_request_samples(registry2)
        client1.get("/api/v1/health/live")
        assert http_request_samples(registry2) == snapshot2

        snapshot1 = http_request_samples(registry1)
        client1.get("/api/v1/health/live")
        after1 = http_request_samples(registry1)
        assert sum(after1.values()) - sum(snapshot1.values()) == 1
        assert sum(snapshot2.values()) == 1
