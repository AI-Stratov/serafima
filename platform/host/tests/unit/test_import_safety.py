import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2] / "src" / "backend"

SUBPROCESS_SCRIPT = r"""
import os
import socket
import sys

def snapshot():
    found = []
    for root, dirs, files in os.walk("."):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            found.append(os.path.normpath(os.path.join(root, name)))
    return sorted(found)

before = snapshot()

real_socket = socket.socket

class NetworkAttempted(RuntimeError):
    pass

class BlockedSocket(real_socket):
    def __init__(self, *args, **kwargs):
        raise NetworkAttempted("сетевое соединение при импорте/create_app")

def blocked(*args, **kwargs):
    raise NetworkAttempted("сетевое соединение при импорте/create_app")

socket.socket = BlockedSocket
socket.create_connection = blocked

import infrastructure.config
import infrastructure.container
import infrastructure.web.app

app = infrastructure.web.app.create_app()
assert app.state.ready is False, "create_app открыл ресурсы: ready выставлен"
assert snapshot() == before, "импорт/create_app создали файлы в рабочем каталоге"
print("OK")
"""


def test_import_and_create_app_without_side_effects(tmp_path) -> None:
    env = {
        k: v
        for k, v in __import__("os").environ.items()
        if not any(
            tag in k.upper()
            for tag in ("JWT", "DB", "DATABASE", "KEYCLOAK", "OFREP", "SENTRY")
        )
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(BACKEND_DIR)

    result = subprocess.run(
        [sys.executable, "-c", SUBPROCESS_SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
    assert result.stdout.strip().endswith("OK")
