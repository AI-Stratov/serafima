from __future__ import annotations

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
    for name in ("application", "domain", "infrastructure"):
        if not (backend / name / "__init__.py").is_file():
            raise pytest.UsageError(f"нет backend: {backend} ({name})")
    sys.path.insert(0, str(backend))
    for name in (
        "application",
        "domain",
        "infrastructure",
        "infrastructure.container.runtime",
        "infrastructure.runtime.profile",
        "infrastructure.runtime.trace",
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
