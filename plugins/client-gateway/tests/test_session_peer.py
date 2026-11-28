"""Peer loss, RPC ownership and unexpected transport fault controls."""

import asyncio
import inspect
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from serafima_plugin_api import ServiceError
from serafima_client_gateway.ui_wire import UiSession, build_ui_hello, d_hello
from serafima_client_gateway.wire import TextSession

from harness_env import make_config


class Env:
    def __init__(self, gate=None):
        self.tasks = []
        self.calls = 0
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.gate = gate
        self.ensure_fault = None
        self.receipt = {"receipt_id": "fixture-receipt", "sequence": 1}

    async def call(self, alias, payload, context):
        if alias == "ensure":
            if self.ensure_fault is not None:
                raise self.ensure_fault
            return {}
        self.calls += 1
        self.started.set()
        try:
            if self.gate is not None:
                await self.gate.wait()
            return self.receipt
        finally:
            self.cancelled.set()

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    async def stop(self):
        for task in self.tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


class Socket:
    def __init__(
        self, frames=(), send_fault=None, receive_fault=None, close_fault=None
    ):
        self.frames = list(frames)
        self.send_fault = send_fault
        self.receive_fault = receive_fault
        self.close_fault = close_fault
        self.sent = []
        self.send_attempts = 0
        self.receiving = asyncio.Event()
        self.receive_finished = asyncio.Event()

    async def receive(self):
        if self.frames:
            return self.frames.pop(0)
        self.receiving.set()
        try:
            if self.receive_fault is not None:
                raise self.receive_fault
            await asyncio.Future()
        finally:
            self.receive_finished.set()

    async def send_text(self, text):
        value = json.loads(text)
        if value.get("type") != "hello":
            self.send_attempts += 1
            if self.send_fault is not None:
                fault, self.send_fault = self.send_fault, RuntimeError(
                    "unexpected send after disconnect"
                )
                raise fault
        self.sent.append(value)

    async def close(self, code=1000, reason=""):
        if self.close_fault is not None:
            raise self.close_fault


def frame(protocol, request_id="req-1"):
    request = {
        "request_id": request_id,
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "input-" + request_id,
        "text": "fixture",
        "mode": "queued",
    }
    payload = (
        request
        if protocol == "text"
        else {"rpc_id": request_id, "op": "text", "input": request}
    )
    return {"type": "websocket.receive", "text": json.dumps(payload)}


def session(protocol, ws, env):
    config = make_config()
    if protocol == "text":
        return TextSession(ws, env, config, "dispatch", "ensure")
    return UiSession(
        ws,
        env,
        build_ui_hello(config.server_id, d_hello(config)),
        dispatch_alias="dispatch",
        ensure_alias="ensure",
        conversations=config.conversations,
    )


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_send_disconnect_wakes_and_joins_blocked_receive(protocol):
    env = Env()
    ws = Socket([frame(protocol)], send_fault=WebSocketDisconnect(1006))
    wire = session(protocol, ws, env)
    try:
        await asyncio.wait_for(wire.run(), 1)
        assert env.calls == 1
        assert ws.send_attempts == 1
        assert ws.receiving.is_set() and ws.receive_finished.is_set()
        assert all(task.done() and task.exception() is None for task in env.tasks)
        assert len(ws.sent) == 1 and ws.sent[0]["type"] == "hello"
    finally:
        await env.stop()


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_queued_replies_and_late_frame_do_not_resend_after_peer_loss(protocol):
    gate = asyncio.Event()
    env = Env(gate)
    ws = Socket(send_fault=WebSocketDisconnect(1006))
    wire = session(protocol, ws, env)
    try:
        await wire._accept_frame(frame(protocol, "req-1"))
        await wire._accept_frame(frame(protocol, "req-2"))
        await asyncio.sleep(0)
        assert env.calls == 2
        gate.set()
        assert await asyncio.gather(*env.tasks, return_exceptions=True) == [None, None]
        assert await wire._accept_frame(frame(protocol, "req-3"))
        assert env.calls == 2 and ws.send_attempts == 1 and ws.sent == []
        assert env.receipt == {"receipt_id": "fixture-receipt", "sequence": 1}
    finally:
        await env.stop()


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_external_cancel_still_propagates_and_joins_rpc_and_receive(protocol):
    env = Env(asyncio.Event())
    ws = Socket([frame(protocol)])
    wire = session(protocol, ws, env)
    run = asyncio.create_task(wire.run())
    try:
        await asyncio.wait_for(env.started.wait(), 1)
        await asyncio.wait_for(ws.receiving.wait(), 1)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert ws.receive_finished.is_set() and env.cancelled.is_set()
        assert all(task.done() for task in env.tasks)
        assert env.calls == 1 and ws.send_attempts == 0
    finally:
        if not run.done():
            run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        await env.stop()


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.parametrize("where", ["send", "receive", "close", "business"])
@pytest.mark.asyncio
async def test_unexpected_runtime_error_is_not_a_peer_disconnect(protocol, where):
    env = Env()
    fault = RuntimeError("synthetic unexpected fault")
    ws = Socket(
        send_fault=fault if where == "send" else None,
        receive_fault=fault if where == "receive" else None,
        close_fault=fault if where == "close" else None,
    )
    wire = session(protocol, ws, env)
    try:
        with pytest.raises(RuntimeError, match="synthetic unexpected fault"):
            if where == "send":
                await wire._accept_frame(frame(protocol))
                await asyncio.gather(*env.tasks)
            elif where == "close":
                await wire._close(1002, "fixture")
            else:
                if where == "business":
                    env.ensure_fault = fault
                await wire.run()
    finally:
        await env.stop()


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_business_disconnect_exception_is_not_from_the_socket(protocol):
    env = Env()
    env.ensure_fault = WebSocketDisconnect(1006)
    try:
        with pytest.raises(WebSocketDisconnect):
            await session(protocol, Socket(), env).run()
    finally:
        await env.stop()


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.parametrize("where", ["receive", "close"])
@pytest.mark.asyncio
async def test_expected_disconnect_from_receive_or_close_finishes_session(
    protocol, where
):
    env = Env()
    ws = Socket(
        receive_fault=WebSocketDisconnect(1000) if where == "receive" else None,
        close_fault=WebSocketDisconnect(1006) if where == "close" else None,
    )
    wire = session(protocol, ws, env)
    try:
        if where == "receive":
            await asyncio.wait_for(wire.run(), 1)
        else:
            await wire._close(1002, "fixture")
        assert await wire._accept_frame(frame(protocol))
        assert env.calls == 0 and ws.send_attempts == 0
    finally:
        await env.stop()


class RefusingEnv(Env):
    def spawn(self, coroutine):
        self.coroutine = coroutine
        raise ServiceError("runtime_stopping", "fixture", {})


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_spawn_refusal_closes_unstarted_rpc_and_keeps_original_error(protocol):
    env = RefusingEnv()
    try:
        with pytest.raises(ServiceError) as failure:
            await session(protocol, Socket(), env)._accept_frame(frame(protocol))
        assert failure.value.code == "runtime_stopping"
        assert inspect.getcoroutinestate(env.coroutine) == inspect.CORO_CLOSED
        assert env.calls == 0
    finally:
        env.coroutine.close()


class ConsumingEnv(Env):
    def spawn(self, coroutine):
        self.coroutine = coroutine
        coroutine.send(None)
        raise RuntimeError("fixture consumed before refusal")


@pytest.mark.parametrize("protocol", ["text", "ui"])
@pytest.mark.asyncio
async def test_failed_spawn_does_not_close_a_coroutine_already_started_by_owner(
    protocol,
):
    env = ConsumingEnv(asyncio.Event())
    try:
        with pytest.raises(RuntimeError, match="consumed before refusal"):
            await session(protocol, Socket(), env)._accept_frame(frame(protocol))
        assert inspect.getcoroutinestate(env.coroutine) == inspect.CORO_SUSPENDED
        assert env.calls == 1 and not env.cancelled.is_set()
    finally:
        env.coroutine.close()
    assert env.cancelled.is_set()
