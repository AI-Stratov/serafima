import os
import subprocess
import sys
from pathlib import Path

import pytest
import uvicorn

from infrastructure.web import server as server_module

BACKEND_DIR = Path(__file__).resolve().parents[2] / "src" / "backend"

LAUNCHER_STARTUP_FAILURE_SCRIPT = r"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from infrastructure.web import server


@asynccontextmanager
async def bad_startup(app):
    raise RuntimeError("startup failed before listener creation")
    yield


server.APP_TARGET = lambda: FastAPI(lifespan=bad_startup)
server.main()
print("main returned")
"""


class FakeServer:
    instances: list["FakeServer"] = []
    started = True

    def __init__(self, config: uvicorn.Config) -> None:
        self.config = config
        self.ran = False
        FakeServer.instances.append(self)

    def run(self) -> None:
        self.ran = True


@pytest.fixture(autouse=True)
def fake_uvicorn_server(monkeypatch: pytest.MonkeyPatch) -> type[FakeServer]:
    FakeServer.instances = []
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    return FakeServer


def test_web_workers_gt_1_rejected_before_server_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEB_WORKERS", "2")

    with pytest.raises(RuntimeError, match="WEB_WORKERS"):
        server_module.build_config()

    assert FakeServer.instances == []


def test_web_reload_true_rejected_before_server_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEB_RELOAD", "true")

    with pytest.raises(RuntimeError, match="WEB_RELOAD"):
        server_module.build_config()

    assert FakeServer.instances == []


def test_normal_path_creates_single_server_on_5000(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("WEB_WORKERS", raising=False)
    monkeypatch.delenv("WEB_RELOAD", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)

    server_module.main()

    assert len(FakeServer.instances) == 1
    served_config = FakeServer.instances[0].config
    assert served_config.host == "127.0.0.1"
    assert served_config.port == 5000
    assert served_config.workers == 1
    assert served_config.reload is False
    assert served_config.factory is True
    assert FakeServer.instances[0].ran is True


def test_main_exits_nonzero_when_startup_fails_before_bind(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("WEB_")
    }
    env["PYTHONPATH"] = str(BACKEND_DIR)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [sys.executable, "-c", LAUNCHER_STARTUP_FAILURE_SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert "Application startup failed" in result.stderr, result.stderr
    assert "main returned" not in result.stdout
    assert result.returncode != 0, result.stderr
