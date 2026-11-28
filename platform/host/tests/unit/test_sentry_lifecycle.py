from contextlib import asynccontextmanager
from unittest.mock import MagicMock

import pytest
import sentry_sdk
from fastapi.testclient import TestClient

from infrastructure.web import app as app_module
from infrastructure.web.app import create_app

DUMMY_DSN = "https://public@example.invalid/1"


@pytest.fixture
def sentry_init(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock(name="sentry_init", return_value=MagicMock(name="guard"))
    monkeypatch.setattr(sentry_sdk, "init", fake)
    return fake


def test_empty_dsn_does_not_initialize_sentry(
    monkeypatch: pytest.MonkeyPatch, sentry_init: MagicMock
) -> None:
    monkeypatch.delenv("SENTRY_DSN", raising=False)

    with TestClient(create_app()):
        assert sentry_init.call_count == 0

    assert sentry_init.return_value.__exit__.call_count == 0


def test_sentry_initialized_once_by_lifespan_and_closed_on_shutdown(
    monkeypatch: pytest.MonkeyPatch, sentry_init: MagicMock
) -> None:
    monkeypatch.setenv("SENTRY_DSN", DUMMY_DSN)

    app = create_app()
    assert sentry_init.call_count == 0
    assert app.state.ready is False

    with TestClient(app):
        assert sentry_init.call_count == 1
        assert app.state.ready is True

    guard = sentry_init.return_value
    guard.__exit__.assert_called_once_with(None, None, None)


def test_sentry_guard_closed_when_next_resource_fails_startup(
    monkeypatch: pytest.MonkeyPatch, sentry_init: MagicMock
) -> None:
    monkeypatch.setenv("SENTRY_DSN", DUMMY_DSN)

    @asynccontextmanager
    async def failing_container_resources(container):
        raise RuntimeError("container resources failed")
        yield

    monkeypatch.setattr(app_module, "container_resources", failing_container_resources)

    app = create_app()
    assert app.state.ready is False

    with pytest.raises(RuntimeError, match="container resources failed"):
        with TestClient(app):
            pass

    assert sentry_init.call_count == 1
    assert app.state.ready is False
    sentry_init.return_value.__exit__.assert_called_once_with(None, None, None)
