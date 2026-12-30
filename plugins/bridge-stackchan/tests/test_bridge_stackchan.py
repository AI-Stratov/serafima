"""Unit and WebSocket integration tests for serafima.bridge.stackchan."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
from types import SimpleNamespace

import httpx
import pytest
import wsproto
import wsproto.events
from serafima_plugin_api import CallContext, PackageIdentity, ServiceError

from serafima_bridge_stackchan.contracts import parse_config
from serafima_bridge_stackchan.plugin import (
    StackchanBridgePlugin,
    create,
)

OWNER = PackageIdentity(
    "serafima-bridge-stackchan",
    "0.1.0",
    "serafima_bridge_stackchan",
    "editable",
    "e" * 64,
    None,
)
CTX = CallContext("run-sc", "call-sc", None)


def _dummy_wav(samples: int = 1600) -> bytes:
    data_size = samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00\x00" * samples)


async def _ws_connect(port: int, path_with_query: str):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
    writer.write(
        ws.send(
            wsproto.events.Request(host=f"127.0.0.1:{port}", target=path_with_query)
        )
    )
    await writer.drain()
    return reader, writer, ws


@pytest.mark.asyncio
async def test_transcribe_chunked_upload_and_fail_closed_config() -> None:
    async def unexpected(*args):
        raise AssertionError("unrequested call")

    env = SimpleNamespace(
        state_dir=None, instance_id="voice_bridge", call=unexpected, artifact=OWNER
    )
    disabled_plugin = create({}, env)
    await disabled_plugin.open()
    try:
        status = await disabled_plugin.provides["stackchan.status.v1"]({}, CTX)
        assert status["ws_enabled"] is False
        assert status["stt_configured"] is False
        delivery = await disabled_plugin.provides["stackchan.speak.v1"](
            {"request_id": "offline-speech", "text": "Проверка"}, CTX
        )
        assert delivery["spoken"] is False and delivery["clients"] == 0

        b64 = base64.b64encode(_dummy_wav()).decode("ascii")
        with pytest.raises(ServiceError) as stt_err:
            await disabled_plugin.provides["voice.transcribe.v1"](
                {"request_id": "tx-1", "audio_b64": b64}, CTX
            )
        assert stt_err.value.code == "stt_not_configured"
    finally:
        await disabled_plugin.close()

    # Fail-closed when ws_enabled=True lacks bearer or TLS
    assert parse_config({}).bearer_env == "SERAFIMA_STACKCHAN_BEARER"
    no_auth_plugin = create({"ws_enabled": True, "allow_insecure_ws": True}, env)
    with pytest.raises(ServiceError) as auth_cfg_err:
        await no_auth_plugin.open()
    assert auth_cfg_err.value.code == "stackchan_auth_config"

    def stt_handler(request: httpx.Request) -> httpx.Response:
        assert b"RIFF" in request.read()
        return httpx.Response(200, json={"text": "Проверь миграцию в SIG-1692"})

    cfg = parse_config({"stt_url": "https://stt.example.local/v1/audio/transcriptions"})
    enabled_plugin = StackchanBridgePlugin(
        cfg, env, stt_transport=httpx.MockTransport(stt_handler)
    )
    await enabled_plugin.open()
    try:
        b64 = base64.b64encode(_dummy_wav()).decode("ascii")
        mid = len(b64) // 2
        await enabled_plugin.provides["voice.chunk.v1"](
            {"upload_id": "up-1", "index": 0, "total": 2, "data_b64": b64[:mid]}, CTX
        )
        await enabled_plugin.provides["voice.chunk.v1"](
            {"upload_id": "up-1", "index": 1, "total": 2, "data_b64": b64[mid:]}, CTX
        )
        res = await enabled_plugin.provides["voice.transcribe.v1"](
            {"request_id": "tx-2", "upload_id": "up-1", "language": "ru"}, CTX
        )
        assert res == {"status": "ok", "text": "Проверь миграцию в SIG-1692"}
        receipt = await enabled_plugin.provides["voice.command.request.v1"](
            {"request_id": "tx-2"}, CTX
        )
        assert receipt == res
    finally:
        await enabled_plugin.close()


@pytest.mark.asyncio
async def test_stackchan_ws_auth_presence_push_and_speech_pipeline(
    monkeypatch,
) -> None:
    monkeypatch.setenv("TEST_STACKCHAN_BEARER", "stackchan-secret")
    monkeypatch.setenv("TEST_STT_TOKEN", "stt-tok")
    feed_state = {"presence_state": "attention", "total_open": 2}
    submitted_texts: list[str] = []

    async def fake_call(alias: str, payload: dict, context):
        if alias == "suggestions_feed":
            return dict(feed_state)
        if alias == "assistant_ensure":
            return {"conversation_ref": {"conversation_id": payload["conversation_id"]}}
        if alias == "assistant_submit":
            submitted_texts.append(payload["text"])
            return {"result": "accepted", "turn_id": "turn-voice-1"}
        raise AssertionError(f"unexpected alias {alias}")

    def stt_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer stt-tok"
        return httpx.Response(200, json={"text": "Что нового по проектам?"})

    cfg = parse_config(
        {
            "ws_enabled": True,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_STACKCHAN_BEARER",
            "stt_url": "https://stt.example.local/v1/audio/transcriptions",
            "stt_token_env": "TEST_STT_TOKEN",
            "poll_interval_seconds": 0.25,
        }
    )
    env = SimpleNamespace(
        state_dir=None, instance_id="voice_bridge", call=fake_call, artifact=OWNER
    )
    plugin = StackchanBridgePlugin(
        cfg, env, stt_transport=httpx.MockTransport(stt_handler)
    )
    await plugin.open()
    await plugin._server.poll_and_broadcast()
    port = plugin._server.bound_port
    assert port is not None

    try:
        # 1. Wrong token gets 401 before upgrade
        bad_r, bad_w, _ = await _ws_connect(port, "/stackchan/v1/ws?token=wrong")
        head = await asyncio.wait_for(bad_r.read(256), timeout=2.0)
        assert b"401 Unauthorized" in head
        bad_w.close()

        # 2. Valid token receives hello, face(urgent), unread(2)
        r, w, ws = await _ws_connect(port, "/stackchan/v1/ws?token=stackchan-secret")
        received: list[dict] = []

        async def read_events(expected_count: int) -> None:
            while len(received) < expected_count:
                data = await asyncio.wait_for(r.read(4096), timeout=3.0)
                assert data
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.TextMessage):
                        received.append(json.loads(ev.data))

        await read_events(3)
        assert received[0] == {"type": "hello", "persona": {"name": "Серафима"}}
        assert received[1] == {"type": "face", "pose": "urgent", "light": "full"}
        assert received[2] == {"type": "unread", "count": 2}

        # 3. Pet touch triggers listen window
        w.write(
            ws.send(
                wsproto.events.TextMessage(
                    data=json.dumps({"type": "touch", "touch": "pet"})
                )
            )
        )
        await w.drain()
        await read_events(4)
        assert received[3]["type"] == "listen"

        # 4. Speech header + binary WAV frames run STT -> assistant.submit.v1 -> restore pose (no premature spoke)
        wav = _dummy_wav(800)
        w.write(
            ws.send(
                wsproto.events.TextMessage(
                    data=json.dumps({"type": "speech", "bytes": len(wav)})
                )
            )
        )
        w.write(ws.send(wsproto.events.BytesMessage(data=wav[:512])))
        w.write(ws.send(wsproto.events.BytesMessage(data=wav[512:])))
        await w.drain()
        await read_events(6)
        assert received[4] == {"type": "face", "pose": "thinking", "light": "full"}
        assert received[5] == {"type": "face", "pose": "urgent", "light": "full"}
        assert submitted_texts == ["Что нового по проектам?"]

        # 5. Abrupt disconnect followed by poll_and_broadcast must not crash server
        w.close()
        await asyncio.sleep(0.05)
        feed_state["presence_state"] = "idle"
        feed_state["total_open"] = 0
        await plugin._server.poll_and_broadcast()
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_stackchan_managed_settings_tts_voice_reply_and_upload_ttl(
    tmp_path, monkeypatch
) -> None:
    conn_dir = tmp_path / "voice-conn"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_VOICE_CONN_DIR", str(conn_dir))
    monkeypatch.setenv("TEST_SC_TTS_BEARER", "sc-secret-2")

    tts_wav = _dummy_wav(400)
    stt_requests: list[bytes] = []
    tts_requests: list[dict] = []

    def stt_handler(request: httpx.Request) -> httpx.Response:
        stt_requests.append(request.read())
        return httpx.Response(200, json={"text": "Что по релизу?"})

    def tts_handler(request: httpx.Request) -> httpx.Response:
        tts_requests.append(json.loads(request.read().decode("utf-8")))
        return httpx.Response(
            200, content=tts_wav, headers={"content-type": "audio/wav"}
        )

    turns: dict[str, dict] = {}

    async def fake_call(alias: str, payload: dict, context):
        if alias == "suggestions_feed":
            return {"presence_state": "idle", "total_open": 0}
        if alias == "assistant_ensure":
            return {"conversation_ref": {"conversation_id": payload["conversation_id"]}}
        if alias == "assistant_submit":
            turns["turn-tts-1"] = {
                "turn_id": "turn-tts-1",
                "state": "answered",
                "text": "Релиз готов к проверке.",
            }
            return {"result": "accepted", "turn_id": "turn-tts-1"}
        if alias == "assistant_get":
            return turns[payload["turn_id"]]
        raise AssertionError(f"unexpected alias {alias}")

    cfg = parse_config(
        {
            "ws_enabled": False,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_SC_TTS_BEARER",
            "connection_dir_env": "TEST_VOICE_CONN_DIR",
            "upload_ttl_seconds": 0.05,
        }
    )
    env = SimpleNamespace(
        state_dir=None,
        instance_id="voice_bridge",
        call=fake_call,
        has_binding=lambda alias: alias == "assistant_get",
        artifact=OWNER,
    )
    plugin = StackchanBridgePlugin(
        cfg,
        env,
        stt_transport=httpx.MockTransport(stt_handler),
        tts_transport=httpx.MockTransport(tts_handler),
    )
    await plugin.open()
    try:
        # 1. Expired upload chunk bucket is evicted by TTL
        b64 = base64.b64encode(_dummy_wav(400)).decode("ascii")
        await plugin.provides["voice.chunk.v1"](
            {"upload_id": "stale-up", "index": 0, "total": 2, "data_b64": b64[:100]},
            CTX,
        )
        await asyncio.sleep(0.08)
        with pytest.raises(ServiceError) as expired_err:
            await plugin.provides["voice.transcribe.v1"]({"upload_id": "stale-up"}, CTX)
        assert expired_err.value.code == "not_found"

        # 2. Managed settings update hot-reloads STT/TTS and starts WS listener
        upd = await plugin.provides["voice.settings.update.v1"](
            {
                "request_id": "vs-1",
                "expected_resource_revision": "s1",
                "stt_url": "https://stt.local/v1/audio/transcriptions",
                "stt_model": "whisper-1",
                "stt_language": "ru",
                "tts_url": "https://tts.local/v1/audio/speech",
                "tts_model": "tts-1",
                "tts_voice": "nova",
                "ws_enabled": True,
                "port": 0,
                "persona_name": "Сима",
            },
            CTX,
        )
        assert upd["resource_revision"] == "s2"
        port = plugin._server.bound_port
        assert port is not None and port > 0

        # STT check succeeds
        check = await plugin.provides["voice.stt.check.v1"]({}, CTX)
        assert check["ok"] is True and len(stt_requests) == 1

        # 3. Connect WS and verify speak pushes voice text + binary WAV frames + reply TTS
        r, w, ws = await _ws_connect(port, "/stackchan/v1/ws?token=sc-secret-2")
        frames: list[tuple[str, object]] = []

        async def recv_frames(count: int) -> None:
            while len(frames) < count:
                data = await asyncio.wait_for(r.read(65536), timeout=3.0)
                assert data
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.TextMessage):
                        frames.append(("text", json.loads(ev.data)))
                    elif isinstance(ev, wsproto.events.BytesMessage):
                        frames.append(("bytes", ev.data))

        await recv_frames(1)
        assert frames[0] == ("text", {"type": "hello", "persona": {"name": "Сима"}})

        spoke = await plugin.provides["stackchan.speak.v1"](
            {"request_id": "sp-1", "text": "Привет"}, CTX
        )
        assert spoke["spoken"] is True and spoke["with_audio"] is True
        await recv_frames(4)
        assert frames[1] == (
            "text",
            {
                "type": "voice",
                "text": "Привет",
                "audio": len(tts_wav),
                "reaction": False,
            },
        )
        assert frames[2] == ("bytes", tts_wav)
        assert frames[3] == ("text", {"type": "spoke", "chars": len("Привет")})
        assert tts_requests[-1]["voice"] == "nova"

        # 4. Speech upload -> transcript -> assistant_get -> reply voice+WAV -> spoke
        speech_wav = _dummy_wav(400)
        w.write(
            ws.send(
                wsproto.events.TextMessage(
                    data=json.dumps({"type": "speech", "bytes": len(speech_wav)})
                )
            )
        )
        w.write(ws.send(wsproto.events.BytesMessage(data=speech_wav)))
        await w.drain()
        await recv_frames(9)
        voice_texts = [
            item[1]
            for item in frames
            if item[0] == "text"
            and isinstance(item[1], dict)
            and item[1].get("type") == "voice"
        ]
        assert any(
            v["text"] == "Релиз готов к проверке." and v["audio"] == len(tts_wav)
            for v in voice_texts
        )
        assert frames[-1] == (
            "text",
            {"type": "spoke", "chars": len("Релиз готов к проверке.")},
        )
        w.close()
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_stt_rejects_oversized_response_and_port_conflict_keeps_settings(
    tmp_path, monkeypatch
) -> None:
    import socket as _socket

    conn_dir = tmp_path / "voice-conn"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_VOICE_GUARD_DIR", str(conn_dir))

    def huge_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (1024 * 1024 + 128))

    async def noop_call(*args):
        return {"presence_state": "idle", "total_open": 0}

    cfg = parse_config(
        {
            "ws_enabled": False,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_SC_TTS_BEARER",
            "connection_dir_env": "TEST_VOICE_GUARD_DIR",
            "stt_url": "https://stt.example.local/v1/audio/transcriptions",
        }
    )
    monkeypatch.setenv("TEST_SC_TTS_BEARER", "sc-secret-2")
    env = SimpleNamespace(
        state_dir=None, instance_id="voice_bridge", call=noop_call, artifact=OWNER
    )
    plugin = StackchanBridgePlugin(
        cfg, env, stt_transport=httpx.MockTransport(huge_handler)
    )
    await plugin.open()
    try:
        b64 = base64.b64encode(_dummy_wav(200)).decode("ascii")
        with pytest.raises(ServiceError) as err:
            await plugin.provides["voice.transcribe.v1"](
                {"request_id": "tx-huge", "audio_b64": b64}, CTX
            )
        assert err.value.code == "stt_bad_response"

        blocker = _socket.create_server(("127.0.0.1", 0))
        occupied_port = blocker.getsockname()[1]
        try:
            with pytest.raises(ServiceError) as bind_err:
                await plugin.provides["voice.settings.update.v1"](
                    {
                        "request_id": "vs-busy",
                        "expected_resource_revision": "s1",
                        "ws_enabled": True,
                        "port": occupied_port,
                    },
                    CTX,
                )
            assert bind_err.value.code == "stackchan_listener_failed"
            snap = await plugin.provides["voice.connection.status.v1"]({}, CTX)
            assert snap["settings_revision"] == "s1"
            assert snap["ws_enabled"] is False
        finally:
            blocker.close()
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_connection_store_wal_and_https_policy(tmp_path) -> None:
    import sqlite3

    from serafima_bridge_stackchan.connection import ManagedVoiceConnectionStore

    conn_dir = tmp_path / "voice-wal"
    conn_dir.mkdir(mode=0o700)
    store = ManagedVoiceConnectionStore(conn_dir)
    snap = store.snapshot()
    assert snap.token_revision == "v1"

    with sqlite3.connect(conn_dir / "voice_connection.sqlite3") as db:
        mode = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    with store._database() as db:
        busy = db.execute("PRAGMA busy_timeout").fetchone()[0]
        assert busy == 5000

    for local_url in (
        "http://127.0.0.1:8080/v1/stt",
        "http://localhost:8080/v1/stt",
        "http://[::1]:8080/v1/stt",
    ):
        receipt = store.update_settings(
            {
                "request_id": f"loc-{hash(local_url)}",
                "expected_resource_revision": store.snapshot().settings_revision,
                "stt_url": local_url,
                "ws_enabled": False,
            }
        )
        assert receipt["stt_url"] == local_url

    for remote_http in (
        "http://stt.example.com/v1/stt",
        "http://198.51.100.5:8080/v1/stt",
    ):
        with pytest.raises(ServiceError) as err:
            store.update_settings(
                {
                    "request_id": f"rem-{hash(remote_http)}",
                    "expected_resource_revision": store.snapshot().settings_revision,
                    "stt_url": remote_http,
                    "ws_enabled": False,
                }
            )
        assert err.value.code == "bad_request"

    port_dir = tmp_path / "voice-port-preserve"
    port_dir.mkdir(mode=0o700)
    port_store = ManagedVoiceConnectionStore(port_dir)
    port_store.update_settings(
        {
            "request_id": "keep-default-port",
            "expected_resource_revision": "s1",
            "stt_url": "https://stt.example.local/v1/stt",
            "ws_enabled": False,
        }
    )
    assert port_store.snapshot().port is None


def _make_wav(
    *,
    channels: int,
    sampwidth: int,
    framerate: int,
    frames: bytes,
) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(framerate)
        wf.writeframes(frames)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_tts_wav_validation_and_pcm_conversion() -> None:
    import io
    import wave

    from serafima_bridge_stackchan.contracts import MAX_TTS_WAV_BYTES
    from serafima_bridge_stackchan.tts import synthesize_wav

    # 1. Corrupt non-WAV rejected
    with pytest.raises(ServiceError) as bad_err:
        await synthesize_wav(
            "hi",
            url="https://tts.local/v1/audio/speech",
            token=None,
            model="tts-1",
            voice="alloy",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b"not-a-wav")
            ),
        )
    assert bad_err.value.code == "tts_bad_audio"

    # 2. Unsupported sample rate rejected
    bad_rate = _make_wav(
        channels=1, sampwidth=2, framerate=4000, frames=b"\x00\x00" * 10
    )
    with pytest.raises(ServiceError) as rate_err:
        await synthesize_wav(
            "hi",
            url="https://tts.local/v1/audio/speech",
            token=None,
            model="tts-1",
            voice="alloy",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=bad_rate)
            ),
        )
    assert rate_err.value.code == "tts_bad_audio"

    # 3. Stereo 16-bit -> mono 16-bit conversion
    stereo_frames = struct.pack("<hhhh", 1000, 3000, -2000, -4000)
    stereo_wav = _make_wav(
        channels=2, sampwidth=2, framerate=24000, frames=stereo_frames
    )
    mono_out = await synthesize_wav(
        "hi",
        url="https://tts.local/v1/audio/speech",
        token=None,
        model="tts-1",
        voice="alloy",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=stereo_wav)
        ),
    )
    with wave.open(io.BytesIO(mono_out), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert struct.unpack("<hh", wf.readframes(2)) == (2000, -3000)

    # 4. 8-bit stereo and 24-bit mono -> 16-bit mono
    u8_wav = _make_wav(
        channels=2, sampwidth=1, framerate=16000, frames=bytes([128, 128, 255, 255])
    )
    u8_out = await synthesize_wav(
        "hi",
        url="https://tts.local/v1/audio/speech",
        token=None,
        model="tts-1",
        voice="alloy",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=u8_wav)),
    )
    with wave.open(io.BytesIO(u8_out), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (
            1,
            2,
            16000,
        )
        assert struct.unpack("<hh", wf.readframes(2)) == (0, 32512)

    s24_frames = (1000 << 8).to_bytes(3, "little", signed=True) + (
        (-2000) << 8
    ).to_bytes(3, "little", signed=True)
    s24_wav = _make_wav(channels=1, sampwidth=3, framerate=16000, frames=s24_frames)
    s24_out = await synthesize_wav(
        "hi",
        url="https://tts.local/v1/audio/speech",
        token=None,
        model="tts-1",
        voice="alloy",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=s24_wav)),
    )
    with wave.open(io.BytesIO(s24_out), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth()) == (1, 2)
        assert struct.unpack("<hh", wf.readframes(2)) == (1000, -2000)

    # 5. Oversized after conversion rejected with tts_bad_audio
    oversized_wav = _make_wav(
        channels=1,
        sampwidth=2,
        framerate=16000,
        frames=b"\x00\x00" * (MAX_TTS_WAV_BYTES // 2 + 16),
    )
    with pytest.raises(ServiceError) as big_err:
        await synthesize_wav(
            "hi",
            url="https://tts.local/v1/audio/speech",
            token=None,
            model="tts-1",
            voice="alloy",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=oversized_wav)
            ),
        )
    assert big_err.value.code == "tts_bad_audio"


@pytest.mark.asyncio
async def test_touch_reactions_fragmented_frames_caps_and_heartbeat(
    monkeypatch,
) -> None:
    from serafima_bridge_stackchan.server import StackchanServer

    monkeypatch.setenv("TEST_SC_HARDEN_BEARER", "secret-harden")

    async def noop_feed():
        return {"presence_state": "idle", "total_open": 0}

    async def noop_submit(text: str):
        return None

    cfg = parse_config(
        {
            "ws_enabled": True,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_SC_HARDEN_BEARER",
        }
    )
    server = StackchanServer(
        cfg,
        feed_reader=noop_feed,
        assistant_submitter=noop_submit,
        ping_interval_seconds=0.05,
        idle_timeout_seconds=0.18,
    )
    await server.start()
    port = server.bound_port
    assert port is not None

    conns = []
    try:
        # 1. Oversized handshake headers rejected with 431
        hr, hw = await asyncio.open_connection("127.0.0.1", port)
        hw.write(
            b"GET /stackchan/v1/ws HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            + (b"X-Pad: a\r\n" * 2000)
        )
        await hw.drain()
        resp = await asyncio.wait_for(hr.read(256), timeout=2.0)
        assert b"431" in resp
        hw.close()

        # 2. Primary client tests touch reactions + fragmented TextMessage + Ping/Pong
        r1, w1, ws1 = await _ws_connect(port, "/stackchan/v1/ws?token=secret-harden")
        conns.append(w1)

        received: list[dict] = []

        async def pump_until(count: int) -> None:
            while len(received) < count:
                chunk = await asyncio.wait_for(r1.read(8192), timeout=2.0)
                assert chunk
                ws1.receive_data(chunk)
                for ev in ws1.events():
                    if isinstance(ev, wsproto.events.Ping):
                        w1.write(ws1.send(ev.response()))
                        await w1.drain()
                    elif isinstance(ev, wsproto.events.TextMessage):
                        received.append(json.loads(ev.data))

        await pump_until(1)
        assert received[0]["type"] == "hello"

        expected_map = {
            "shake": "dizzy",
            "upturn": "upturned",
            "fall_forward": "fell_forward",
            "fall_back": "fell_back",
            "fall_left": "fell_left",
            "fall_right": "fell_right",
            "settle": "calmed",
            "near": "noticed",
            "poke": "startled",
        }
        for touch_name, expected_reaction in expected_map.items():
            raw_json = json.dumps({"type": "touch", "touch": touch_name})
            mid = len(raw_json) // 2
            w1.write(
                ws1.send(
                    wsproto.events.TextMessage(
                        data=raw_json[:mid], message_finished=False
                    )
                )
            )
            w1.write(
                ws1.send(
                    wsproto.events.TextMessage(
                        data=raw_json[mid:], message_finished=True
                    )
                )
            )
            await w1.drain()

        await pump_until(1 + len(expected_map))
        for idx, expected_reaction in enumerate(expected_map.values(), start=1):
            assert received[idx] == {
                "type": "react",
                "reaction": expected_reaction,
            }

        # Keep alive past idle_timeout via Ping/Pong
        deadline = asyncio.get_running_loop().time() + 0.25
        while asyncio.get_running_loop().time() < deadline:
            try:
                chunk = await asyncio.wait_for(r1.read(1024), timeout=0.08)
                if chunk:
                    ws1.receive_data(chunk)
                    for ev in ws1.events():
                        if isinstance(ev, wsproto.events.Ping):
                            w1.write(ws1.send(ev.response()))
                            await w1.drain()
            except TimeoutError:
                pass
        assert server.client_count == 1

        # 3. MAX_CLIENTS = 4 enforcement (3 more allowed, 5th rejected with 503)
        for _ in range(3):
            r_extra, w_extra, ws_extra = await _ws_connect(
                port, "/stackchan/v1/ws?token=secret-harden"
            )
            conns.append(w_extra)
            ws_extra.receive_data(
                await asyncio.wait_for(r_extra.read(1024), timeout=2.0)
            )
            list(ws_extra.events())
        assert server.client_count == 4

        r5, w5, _ = await _ws_connect(port, "/stackchan/v1/ws?token=secret-harden")
        head5 = await asyncio.wait_for(r5.read(256), timeout=2.0)
        assert b"503" in head5
        w5.close()

        # 4. Half-open silent clients close deterministically after idle_timeout
        await asyncio.sleep(0.30)
        assert server.client_count == 0

        # 5. Oversized JSON text frame (>64 KiB) closes connection
        r_big, w_big, ws_big = await _ws_connect(
            port, "/stackchan/v1/ws?token=secret-harden"
        )
        conns.append(w_big)
        ws_big.receive_data(await asyncio.wait_for(r_big.read(1024), timeout=2.0))
        list(ws_big.events())
        w_big.write(ws_big.send(wsproto.events.TextMessage(data="x" * (65 * 1024))))
        await w_big.drain()
        await asyncio.sleep(0.05)
        assert server.client_count == 0
    finally:
        for w in conns:
            w.close()
        await server.stop()


@pytest.mark.asyncio
async def test_managed_token_removal_origin_isolation_and_early_upload_read(
    tmp_path, monkeypatch
) -> None:
    from serafima_bridge_stackchan.connection import ManagedVoiceConnectionStore

    conn_dir = tmp_path / "voice-tok"
    conn_dir.mkdir(mode=0o700)
    monkeypatch.setenv("TEST_VOICE_TOK_DIR", str(conn_dir))
    monkeypatch.setenv("TEST_ENV_STT_TOKEN", "env-stt-secret")
    monkeypatch.setenv("TEST_ENV_SC_BEARER", "sc-tok-bearer")

    stt_auth_headers: list[str | None] = []
    tts_auth_headers: list[str | None] = []

    def stt_handler(request: httpx.Request) -> httpx.Response:
        stt_auth_headers.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"text": "ok"})

    def tts_handler(request: httpx.Request) -> httpx.Response:
        tts_auth_headers.append(request.headers.get("authorization"))
        return httpx.Response(200, content=_dummy_wav(200))

    async def fake_call(alias: str, payload: dict, context):
        return {"presence_state": "idle", "total_open": 0}

    cfg = parse_config(
        {
            "ws_enabled": False,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_ENV_SC_BEARER",
            "connection_dir_env": "TEST_VOICE_TOK_DIR",
            "stt_token_env": "TEST_ENV_STT_TOKEN",
            "stt_url": "https://voice.example.local/v1/audio/transcriptions",
            "tts_url": "https://other-tts.example.local/v1/audio/speech",
        }
    )
    env = SimpleNamespace(
        state_dir=None,
        instance_id="voice_bridge",
        call=fake_call,
        has_binding=lambda alias: alias == "assistant_get",
        artifact=OWNER,
    )
    plugin = StackchanBridgePlugin(
        cfg,
        env,
        stt_transport=httpx.MockTransport(stt_handler),
        tts_transport=httpx.MockTransport(tts_handler),
    )
    await plugin.open()
    try:
        # 1. Unmodified v1 uses env token for STT, does NOT leak to different TTS origin
        b64 = base64.b64encode(_dummy_wav(200)).decode("ascii")
        st_v1 = await plugin.provides["voice.connection.status.v1"]({}, CTX)
        assert st_v1["stt_token_configured"] is True
        await plugin.provides["voice.transcribe.v1"]({"audio_b64": b64}, CTX)
        assert stt_auth_headers[-1] == "Bearer env-stt-secret"
        await plugin.provides["stackchan.speak.v1"]({"text": "hi"}, CTX)
        assert tts_auth_headers[-1] is None

        # 2. Same origin TTS reuses STT token
        await plugin.provides["voice.settings.update.v1"](
            {
                "request_id": "vs-same",
                "expected_resource_revision": "s1",
                "stt_url": "https://voice.example.local/v1/audio/transcriptions",
                "tts_url": "https://voice.example.local/v1/audio/speech",
                "ws_enabled": False,
            },
            CTX,
        )
        await plugin.provides["stackchan.speak.v1"]({"text": "hi2"}, CTX)
        assert tts_auth_headers[-1] == "Bearer env-stt-secret"

        # 3. Managed replace -> remove must NOT fall back to os.environ
        store = ManagedVoiceConnectionStore(conn_dir)
        r_rep = store.mutate_token(
            instance_id="voice_bridge",
            capability_sha256="a" * 64,
            request_id="tok-1",
            expected_revision="v1",
            operation="replace",
            secret="managed-secret",
        )
        assert r_rep["resource_revision"] == "v2"
        await plugin.provides["voice.transcribe.v1"]({"audio_b64": b64}, CTX)
        assert stt_auth_headers[-1] == "Bearer managed-secret"

        r_rem = store.mutate_token(
            instance_id="voice_bridge",
            capability_sha256="a" * 64,
            request_id="tok-2",
            expected_revision="v2",
            operation="remove",
            secret=None,
        )
        assert r_rem["resource_revision"] == "v3"
        st_v3 = await plugin.provides["voice.connection.status.v1"]({}, CTX)
        assert st_v3["stt_token_configured"] is False
        await plugin.provides["voice.transcribe.v1"]({"audio_b64": b64}, CTX)
        assert stt_auth_headers[-1] is None
        await plugin.provides["stackchan.speak.v1"]({"text": "hi3"}, CTX)
        assert tts_auth_headers[-1] is None

        # 4. Early _take_uploaded_wav does NOT destroy in-progress upload
        mid = len(b64) // 2
        await plugin.provides["voice.chunk.v1"](
            {"upload_id": "up-early", "index": 0, "total": 2, "data_b64": b64[:mid]},
            CTX,
        )
        with pytest.raises(ServiceError) as early_err:
            await plugin.provides["voice.transcribe.v1"]({"upload_id": "up-early"}, CTX)
        assert early_err.value.code == "bad_request"
        await plugin.provides["voice.chunk.v1"](
            {"upload_id": "up-early", "index": 1, "total": 2, "data_b64": b64[mid:]},
            CTX,
        )
        ok_res = await plugin.provides["voice.transcribe.v1"](
            {"upload_id": "up-early"}, CTX
        )
        assert ok_res == {"status": "ok", "text": "ok"}
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_reply_poll_deadline_120s_and_cancels_on_disconnect(
    monkeypatch,
) -> None:
    from serafima_bridge_stackchan.plugin import _REPLY_POLL_TIMEOUT_SECONDS

    assert _REPLY_POLL_TIMEOUT_SECONDS == 120.0
    monkeypatch.setenv("TEST_CANCEL_BEARER", "cancel-secret")

    poll_calls = 0

    async def fake_call(alias: str, payload: dict, context):
        nonlocal poll_calls
        if alias == "suggestions_feed":
            return {"presence_state": "idle", "total_open": 0}
        if alias == "assistant_ensure":
            return {"conversation_ref": {"conversation_id": payload["conversation_id"]}}
        if alias == "assistant_submit":
            return {"result": "accepted", "turn_id": "turn-slow"}
        if alias == "assistant_get":
            poll_calls += 1
            return {"turn_id": "turn-slow", "state": "running"}
        raise AssertionError(f"unexpected alias {alias}")

    cfg = parse_config(
        {
            "ws_enabled": True,
            "allow_insecure_ws": True,
            "bind_host": "127.0.0.1",
            "port": 0,
            "bearer_env": "TEST_CANCEL_BEARER",
            "stt_url": "https://stt.local/v1/audio/transcriptions",
        }
    )
    env = SimpleNamespace(
        state_dir=None,
        instance_id="voice_bridge",
        call=fake_call,
        has_binding=lambda alias: alias == "assistant_get",
        artifact=OWNER,
    )
    plugin = StackchanBridgePlugin(
        cfg,
        env,
        stt_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"text": "долго думай"})
        ),
    )
    await plugin.open()
    try:
        port = plugin._server.bound_port
        assert port is not None
        r, w, ws = await _ws_connect(port, "/stackchan/v1/ws?token=cancel-secret")
        ws.receive_data(await asyncio.wait_for(r.read(1024), timeout=2.0))
        list(ws.events())

        wav = _dummy_wav(200)
        w.write(
            ws.send(
                wsproto.events.TextMessage(
                    data=json.dumps({"type": "speech", "bytes": len(wav)})
                )
            )
        )
        w.write(ws.send(wsproto.events.BytesMessage(data=wav)))
        await w.drain()

        for _ in range(40):
            if poll_calls >= 1:
                break
            await asyncio.sleep(0.02)
        assert poll_calls >= 1

        # Disconnect the only WS session -> pending reply poll must cancel immediately
        w.close()
        await asyncio.sleep(0.05)
        calls_after_close = poll_calls
        await asyncio.sleep(0.6)
        assert poll_calls == calls_after_close
    finally:
        await plugin.close()
