from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path

import pytest

from sc_common import host_env  # noqa: F401
from text_common import gateway_secrets  # noqa: F401

BACKEND_COPY = Path(
    os.environ.get("K8_BACKEND_COPY")
    or Path(__file__).resolve().parents[2] / "platform/host/src/backend"
)


def pytest_addoption(parser):
    parser.addoption(
        "--require-host-backend",
        action="store_true",
        help="Требовать исходники Host и проверить источник импортов",
    )


def pytest_sessionstart(session):
    if not session.config.getoption("require_host_backend"):
        return
    backend = BACKEND_COPY.resolve()
    for name in ("application", "common", "domain", "infrastructure"):
        if not (backend / name / "__init__.py").is_file():
            raise pytest.UsageError(f"нет backend: {backend} ({name})")
    sys.path.insert(0, str(backend))
    for name in (
        "application",
        "common",
        "domain",
        "infrastructure",
        "infrastructure.container.runtime",
        "infrastructure.runtime.profile",
        "infrastructure.runtime.trace",
        "infrastructure.cli",
    ):
        expected = backend.joinpath(*name.split("."))
        expected = (
            expected / "__init__.py"
            if expected.is_dir()
            else expected.with_suffix(".py")
        )
        try:
            spec = importlib.util.find_spec(name)
            origin = Path(spec.origin).resolve() if spec and spec.origin else None
        except (ImportError, ValueError) as error:
            raise pytest.UsageError(f"не определён источник backend {name}") from error
        if (
            origin is None
            or origin != expected.resolve()
            or not origin.is_relative_to(backend)
        ):
            raise pytest.UsageError(f"неверный источник backend {name}: {origin}")


def pytest_report_header(config):
    if config.getoption("require_host_backend"):
        return f"Host backend: {BACKEND_COPY.resolve()} (источник подтверждён)"


def host_module(name: str):
    if not (BACKEND_COPY / name.split(".")[0]).is_dir():
        pytest.skip(f"нет копии backend: {BACKEND_COPY} (задайте K8_BACKEND_COPY)")
    if str(BACKEND_COPY) not in sys.path:
        sys.path.insert(0, str(BACKEND_COPY))
    return importlib.import_module(name)


@pytest.fixture(scope="session")
def invoke_module():
    return host_module("infrastructure.container.runtime")


@pytest.fixture(scope="session")
def profile_module():
    return host_module("infrastructure.runtime.profile")


@pytest.fixture(scope="session")
def trace_module():
    return host_module("infrastructure.runtime.trace")


@pytest.fixture(scope="session")
def runtime_cls(invoke_module):
    return invoke_module.Runtime


def fixture_profile(profile_module, plugins: list[dict]):
    return profile_module.build_profile(
        {
            "profile_version": 1,
            "host": {"grace_seconds": 30, "cancel_seconds": 5, "close_seconds": 5},
            "plugins": plugins,
        }
    )


def formatter_plugins() -> list[dict]:
    spec = {
        "distribution": "serafima-example-formatter",
        "factory": "serafima_example_formatter.plugin:create",
        "config": {},
        "bindings": {},
    }
    return [
        {"id": "formatter", **spec},
        {"id": "formatter_2", **spec},
    ]
