import asyncio
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("SERAFIMA_HOST_TRACE_PAYLOADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "backend"))


if sys.platform.startswith("win"):

    @pytest.yield_fixture(scope="session")
    def event_loop():

        policy = asyncio.WindowsSelectorEventLoopPolicy()
        res = policy.new_event_loop()
        asyncio.set_event_loop(res)
        res._close = res.close
        res.close = lambda: None
        yield res
        res._close()

else:

    @pytest.fixture(scope="session")
    def event_loop():
        return asyncio.get_event_loop()


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory):
    from tests.unit.runtime.conftest import build_fixtures

    yield from build_fixtures(tmp_path_factory)
