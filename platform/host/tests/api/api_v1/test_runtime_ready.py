from types import SimpleNamespace

from fastapi.testclient import TestClient

from infrastructure.config import AppSettings
from infrastructure.web.app import create_app
from tests.unit.runtime.conftest import (
    lifecycle_module,
    plugin_table,
    profile_toml,
    write_profile,
)


def _settings(tmp_path) -> AppSettings:
    lifecycle_module()
    write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    return AppSettings(
        HOST_PROFILE=str(tmp_path / "profile.toml"),
        HOST_DATA_DIR=str(tmp_path / "data"),
        _env_file=None,
    )


def test_ready_serves_runtime_scope_inside_lifespan(tmp_path, fixtures) -> None:
    app = create_app(_settings(tmp_path))
    assert app.state.runtime is None

    with TestClient(app) as client:
        runtime = app.state.runtime
        assert runtime is not None
        assert runtime.ready is True
        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "scope": "runtime"}

        live = client.get("/api/v1/health/live")
        assert live.status_code == 200

    assert app.state.runtime is None
    after = TestClient(app).get("/api/v1/health/ready")
    assert after.status_code == 503
    assert after.json() == {"status": "not_ready", "scope": "shell"}


def test_ready_reports_runtime_states_without_lifespan() -> None:
    app = create_app()
    app.state.runtime = SimpleNamespace(ready=True)
    ready = TestClient(app).get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "scope": "runtime"}

    app.state.runtime = SimpleNamespace(ready=False)
    not_ready = TestClient(app).get("/api/v1/health/ready")
    assert not_ready.status_code == 503
    assert not_ready.json() == {"status": "not_ready", "scope": "runtime"}
