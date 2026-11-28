import asyncio
import json

import pytest

from serafima_client_gateway.ui_wire import PushHub, UiSession, build_ui_hello

from harness_env import build_ui
from test_wire import FakeWebSocket


@pytest.mark.asyncio
async def test_ui_push_hub_opt_in_and_cleanup(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    hub = PushHub()

    ws_sub = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {
                    "rpc_id": "sub-1",
                    "op": "events.subscribe",
                    "input": {"topics": ["suggestions.feed"]},
                }
            )
        ],
        env=env,
    )
    ws_other = FakeWebSocket([], env=env)
    hello = build_ui_hello("ui-gw-test", None)
    s_sub = UiSession(ws_sub, env, hello, push_hub=hub)
    s_other = UiSession(ws_other, env, hello, push_hub=hub)

    # Keep ws_sub open briefly while hub publishes, then close both cleanly
    s_sub._push_hub.subscribe(s_sub, ["suggestions.feed"])
    try:
        delivered = await hub.publish(
            "suggestions.feed", {"presence_state": "attention", "total_open": 1}
        )
        assert delivered == 1
        assert len(ws_sub.sent) == 1
        assert json.loads(ws_sub.sent[0]) == {
            "type": "event",
            "topic": "suggestions.feed",
            "payload": {"presence_state": "attention", "total_open": 1},
        }
        assert ws_other.sent == []

        # Full RPC subscribe inside session run + cleanup on disconnect
        await s_sub.run()
        assert any(
            json.loads(raw).get("rpc_id") == "sub-1" and json.loads(raw).get("ok")
            for raw in ws_sub.sent
        )
        # After run() finishes, session is unsubscribed so further publish delivers 0
        delivered_after = await hub.publish(
            "suggestions.feed", {"presence_state": "idle", "total_open": 0}
        )
        assert delivered_after == 0
    finally:
        await s_other._close(1000, "done")
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_ui_push_hub_drops_stalled_subscriber_without_blocking(
    tmp_path, monkeypatch
):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    hub = PushHub()

    class _StalledWebSocket(FakeWebSocket):
        async def send_text(self, data: str) -> None:
            raise TimeoutError("slow client")

    ws_slow = _StalledWebSocket([], env=env)
    ws_fast = FakeWebSocket([], env=env)
    hello = build_ui_hello("ui-gw-test", None)
    s_slow = UiSession(ws_slow, env, hello, push_hub=hub)
    s_fast = UiSession(ws_fast, env, hello, push_hub=hub)
    hub.subscribe(s_slow, ["suggestions.feed"])
    hub.subscribe(s_fast, ["suggestions.feed"])
    try:
        delivered = await hub.publish(
            "suggestions.feed", {"presence_state": "attention", "total_open": 1}
        )
        assert delivered == 1
        assert len(ws_fast.sent) == 1
        assert s_slow not in hub._topics.get("suggestions.feed", set())
        assert s_slow.closed is True
        await asyncio.gather(*env.spawned, return_exceptions=True)
        assert ws_slow.closed == (1001, "slow consumer")
    finally:
        await s_slow._close(1000, "done")
        await s_fast._close(1000, "done")
        await plugin.close()
        await env.cancel_spawned()
