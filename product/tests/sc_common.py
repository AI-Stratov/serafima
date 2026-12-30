"""Self-contained Host test fixture and stub plugins for personal assistant tests."""

from __future__ import annotations

import importlib
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
NEXT = REPO.parent
HOST_BACKEND = NEXT / "platform" / "host" / "src" / "backend"

SC_DISTRIBUTION = "sc4b-test-plugins"

SC_ECHO_MODEL_SOURCE = """
import asyncio
import hashlib
import json
from pathlib import Path

from serafima_plugin_api import ConfigError

CONTRACT = "model.complete.v0"


class ScEchoModel:
    api_version = "0.1"
    plugin_id = "sc4b.test.model"
    requires = {}
    contributions = ()

    def __init__(self, config):
        self._hold_dir = Path(config["hold_dir"]) if config.get("hold_dir") else None
        self._started = Path(config["started_path"]) if config.get("started_path") else None
        self._log = Path(config["log_path"]) if config.get("log_path") else None
        self.provides = {CONTRACT: self._complete}

    async def open(self):
        pass

    async def close(self):
        pass

    def _hold_file(self, text):
        if self._hold_dir is None:
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        return self._hold_dir / f"{digest}.hold"

    async def _complete(self, payload, context):
        messages = payload["messages"]
        if self._started is not None:
            self._started.write_text("", encoding="utf-8")
        hold = self._hold_file(str(messages[-1]["content"]))
        if hold is not None:
            while hold.exists():
                await asyncio.sleep(0.02)
        if self._log is not None:
            with self._log.open("a", encoding="utf-8") as log:
                log.write(json.dumps(messages, ensure_ascii=False) + "\\n")
        text = str(messages[-1]["content"])
        if '"rewrite_instruction"' in text:
            reply_content = json.dumps({"body": "Переписанный черновик"}, ensure_ascii=False)
        else:
            reply_content = f"Ответ: {text}"
        message = {"role": "assistant", "content": reply_content, "tool_calls": []}
        return {"message": message, "finish_reason": "stop"}


def create(config, env):
    if not set(config) <= {"hold_dir", "started_path", "log_path"}:
        raise ConfigError("неожиданный config модели SC4b")
    return ScEchoModel(config)
"""


@pytest.fixture(scope="session")
def host_env(tmp_path_factory):
    backend = tmp_path_factory.mktemp("sc4b-host")
    for name in ("application", "domain", "infrastructure"):
        shutil.copytree(
            HOST_BACKEND / name,
            backend / name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    shutil.copy2(HOST_BACKEND / "__init__.py", backend / "__init__.py")

    plugins = tmp_path_factory.mktemp("sc4b-plugins")
    (plugins / "sc_echo_model.py").write_text(SC_ECHO_MODEL_SOURCE, encoding="utf-8")
    (plugins / "__init__.py").write_text("", encoding="utf-8")
    dist = plugins / f"{SC_DISTRIBUTION.replace('-', '_')}-0.1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {SC_DISTRIBUTION}\nVersion: 0.1.0\n",
        encoding="utf-8",
    )
    (dist / "RECORD").write_text(
        "__init__.py,,\n" "sc_echo_model.py,,\n",
        encoding="utf-8",
    )
    for path in (backend, plugins):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))

    return SimpleNamespace(
        backend=backend,
        plugins=plugins,
        runtime_module=importlib.import_module("infrastructure.container.runtime"),
        profile_module=importlib.import_module("infrastructure.runtime.profile"),
        trace_module=importlib.import_module("infrastructure.runtime.trace"),
    )
