import asyncio

import pytest
from fastapi import FastAPI

from infrastructure.bootstrap import shell_bootstrap


class TrackingResource:
    def __init__(self, fail_on_enter: bool = False) -> None:
        self.fail_on_enter = fail_on_enter
        self.opens = 0
        self.closes = 0

    async def __aenter__(self) -> "TrackingResource":
        self.opens += 1
        if self.fail_on_enter:
            raise RuntimeError("ресурс не открылся")
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        self.closes += 1
        return False


def test_bootstrap_success_sets_ready_and_closes_once() -> None:
    app = FastAPI()
    resource = TrackingResource()

    async def run() -> None:
        async with shell_bootstrap(app, [resource]):
            assert app.state.ready is True
            assert resource.opens == 1
            assert resource.closes == 0
        assert app.state.ready is False

    asyncio.run(run())
    assert resource.opens == 1
    assert resource.closes == 1


def test_bootstrap_failure_closes_opened_and_keeps_not_ready() -> None:
    app = FastAPI()
    opened = TrackingResource()
    failed = TrackingResource(fail_on_enter=True)

    async def run() -> None:
        async with shell_bootstrap(app, [opened, failed]):  # pragma: no cover
            raise AssertionError("lifespan не должен начаться при отказе startup")

    with pytest.raises(RuntimeError, match="ресурс не открылся"):
        asyncio.run(run())

    assert opened.opens == 1
    assert opened.closes == 1
    assert failed.opens == 1
    assert app.state.ready is False
