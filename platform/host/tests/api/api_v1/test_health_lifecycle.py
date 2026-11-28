from typing import Any

from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, generate_latest

from infrastructure.web.app import create_app


def http_request_samples(
    registry: CollectorRegistry,
) -> dict[tuple[tuple[str, Any], ...], float]:
    samples: dict[tuple[tuple[str, Any], ...], float] = {}
    for metric_family in registry.collect():
        for sample in metric_family.samples:
            if sample.name == "http_requests_total":
                samples[tuple(sorted(sample.labels.items()))] = sample.value
    return samples


def test_live_and_ready_inside_lifespan() -> None:
    app = create_app()

    with TestClient(app) as client:
        live = client.get("/api/v1/health/live")
        assert live.status_code == 200
        assert live.json() == {"status": "alive"}

        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "scope": "shell"}


def test_live_request_increments_http_requests_total() -> None:
    app = create_app()
    registry: CollectorRegistry = app.state.prometheus_registry

    with TestClient(app) as client:
        before = http_request_samples(registry)
        assert client.get("/api/v1/health/live").status_code == 200
        after = http_request_samples(registry)

    live_labels = [dict(labels) for labels in after if labels not in before]
    assert len(live_labels) == 1
    assert live_labels[0]["handler"] == "/api/v1/health/live"
    assert live_labels[0]["method"] == "GET"
    assert sum(after.values()) - sum(before.values()) == 1


def metric_family_names(text: str) -> set[str]:
    return {line.split()[2] for line in text.splitlines() if line.startswith("# TYPE ")}


def test_metrics_endpoint_serves_exactly_app_registry() -> None:
    from prometheus_client import Counter

    app = create_app()
    registry: CollectorRegistry = app.state.prometheus_registry
    probe = Counter(
        "s3_registry_probe_total", "маркер реестра этого app", registry=registry
    )
    probe.inc(7)

    with TestClient(app) as client:
        body = client.get("/api/v1/metrics").text

    assert "s3_registry_probe_total 7.0" in body
    assert metric_family_names(body) == metric_family_names(
        generate_latest(registry).decode()
    )
    assert "python_info" not in body
    assert 'handler="/api/v1/health/live"' not in body


def test_not_ready_before_lifespan_and_after_exit() -> None:
    app = create_app()
    assert app.state.ready is False

    before = TestClient(app).get("/api/v1/health/ready")
    assert before.status_code == 503
    assert before.json() == {"status": "not_ready", "scope": "shell"}

    with TestClient(app):
        assert app.state.ready is True

    assert app.state.ready is False
    after = TestClient(app).get("/api/v1/health/ready")
    assert after.status_code == 503
    assert after.json() == {"status": "not_ready", "scope": "shell"}
