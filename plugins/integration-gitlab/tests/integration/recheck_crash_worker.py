"""Owned synthetic process that stops inside one admitted recheck model call."""

import asyncio
import importlib.metadata
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
from serafima_plugin_api import PackageIdentity

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from serafima_gitlab import managed
from serafima_gitlab.connection import ManagedConnectionStore
from serafima_gitlab.infrastructure.http import GitLabHttp
from test_rechecks import intent, unknown
from test_watch import CTX, Fixture


async def main(root: Path):
    fixture = Fixture()
    os.environ["CRASH_RECHECK_CONNECTION"] = str(root / "credentials")
    managed.GitLabHttp = lambda config, *, token: GitLabHttp(
        config, token=token, transport=httpx.MockTransport(fixture.http)
    )
    env = SimpleNamespace(
        state_dir=root / "plugin",
        instance_id="gitlab",
        call=fixture.model,
        artifact=PackageIdentity(
            "serafima-integration-gitlab",
            importlib.metadata.version("serafima-integration-gitlab"),
            "serafima_gitlab",
            "editable",
            "a" * 64,
            None,
        ),
    )
    plugin = managed.create_managed(
        {"connection_dir_env": "CRASH_RECHECK_CONNECTION"}, env
    )
    await plugin.open()
    credentials = ManagedConnectionStore(root / "credentials")
    _, item = await unknown((plugin, credentials, fixture, None))
    request = await intent(plugin, item, "crash-explicit")
    receipt = await plugin.recheck(request, CTX)
    fixture.hold_model = True
    running = asyncio.create_task(plugin.run())
    await fixture.entered.wait()
    temporary = root / "held.tmp"
    with temporary.open("w") as stream:
        json.dump(
            {
                "pid": os.getpid(),
                "receipt": receipt,
                "read": {
                    "prior_report": item["ref"],
                    "revision_json": item["revision_json"],
                },
            },
            stream,
        )
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(root / "held.json")
    try:
        await asyncio.Event().wait()
    finally:
        await plugin.close()
        await running


asyncio.run(main(Path(sys.argv[1])))
