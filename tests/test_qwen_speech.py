"""Labeled websocket substitutes prove contracts, not live provider access or sound quality."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from voice_agent.qwen_speech import QwenSpeechClient, QwenSpeechError


def settings():
    return SimpleNamespace(
        qwen_speech_api_key="private-test-key", qwen_speech_workspace_id="ws-test",
        qwen_speech_ws_url="wss://ws-test.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference",
        qwen_asr_model="qwen-audio-3.1-asr-flash-streaming",
        qwen_tts_model="qwen-audio-3.1-tts-flash", qwen_tts_voice="Emily_v3.1",
        max_utterance_seconds=2,
    )


class FakeDuplexSocket:
    """Protocol fixture: never contacts a model or synthesizes real speech."""

    def __init__(self, fail=False):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.fail = fail
        self.task_id = None
        self.kind = None

    def event(self, kind, payload=None, **header):
        self.incoming.put_nowait(json.dumps({
            "header": {"event": kind, "task_id": self.task_id, **header},
            "payload": payload or {},
        }))

    async def send(self, data):
        self.sent.append(data)
        if isinstance(data, bytes):
            self.event("result-generated", {"output": {"sentence": {
                "sentence_id": 0, "text": "Interim must not become a business turn", "sentence_end": False,
            }}})
            return
        message = json.loads(data)
        action = message["header"]["action"]
        if action == "run-task":
            self.task_id = message["header"]["task_id"]
            self.kind = message["payload"]["task"]
            if self.fail:
                self.event("task-failed", error_code="InvalidApiKey", error_message="DO NOT LEAK PRIVATE BODY")
            else:
                self.event("task-started")
        elif action == "finish-task":
            if self.kind == "asr":
                for _ in range(2):
                    self.event("result-generated", {"output": {"sentence": {
                        "sentence_id": 0, "text": "What are your hours?", "sentence_end": True,
                    }}})
            else:
                # Native binary websocket fragments need not themselves align to PCM16.
                self.incoming.put_nowait(b"\x01")
                self.incoming.put_nowait(b"\x00\x02\x00")
            self.event("task-finished", {"usage": {"duration": 1}})

    async def recv(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True


def connect_fixture(monkeypatch, socket):
    async def fake_connect(url, **kwargs):
        assert url.endswith("ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference")
        assert kwargs["additional_headers"]["Authorization"] == "Bearer private-test-key"
        assert kwargs["proxy"] is None
        assert kwargs["max_queue"] == 8
        return socket
    monkeypatch.setattr("voice_agent.qwen_speech.connect", fake_connect)


@pytest.mark.asyncio
async def test_audio_is_sent_before_finish_and_only_final_sentences_return(monkeypatch):
    socket = FakeDuplexSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = await client.start_stream("turn-1")
    await stream.send(bytes(640))
    await asyncio.sleep(0)
    assert socket.sent[1] == bytes(640)
    assert len(socket.sent) == 2  # A real caller frame went out before finish-task.
    assert stream.sentences == {}
    assert stream.latest_text == "Interim must not become a business turn"
    socket.event("result-generated", {"output": {"sentence": {
        "text": "Heartbeat must not replace speech", "heartbeat": True, "sentence_end": False,
    }}})
    await asyncio.sleep(0)
    assert stream.latest_text == "Interim must not become a business turn"
    assert stream.sentences == {}
    result = await stream.finish()
    assert result["text"] == "What are your hours?"  # Duplicate final event is idempotent.
    assert stream.latest_text == "What are your hours?"
    assert result["usage"] == {"duration": 1}
    await client.close()
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_cancel_closes_live_recognition_and_prevents_late_input(monkeypatch):
    socket = FakeDuplexSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = await client.start_stream("turn-1")
    await stream.send(bytes(640))
    await client.cancel("turn-1")
    assert socket.closed and stream.receiver.done()
    with pytest.raises(QwenSpeechError, match="closed"):
        await stream.send(bytes(640))
    assert not client.jobs


@pytest.mark.asyncio
async def test_asr_input_is_bounded(monkeypatch):
    socket = FakeDuplexSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = await client.start_stream("turn-1")
    with pytest.raises(QwenSpeechError, match="limit"):
        await stream.send(bytes(64002))
    await stream.close()
    assert socket.closed


@pytest.mark.asyncio
async def test_tts_uses_pcm_duplex_protocol_and_validates_complete_waveform(monkeypatch):
    socket = FakeDuplexSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    wave = await client.synthesize("Hello.", "phrase-1")
    assert wave.pcm == b"\x01\x00\x02\x00"
    assert wave.sample_rate == 24000
    commands = [json.loads(value) for value in socket.sent]
    assert [command["header"]["action"] for command in commands] == ["run-task", "continue-task", "finish-task"]
    assert commands[0]["payload"]["parameters"] == {
        "text_type": "PlainText", "voice": "Emily_v3.1", "format": "pcm", "sample_rate": 24000,
    }
    await client.close()
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_provider_failure_is_sanitized_and_connection_closed(monkeypatch):
    socket = FakeDuplexSocket(fail=True)
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    with pytest.raises(QwenSpeechError, match="InvalidApiKey") as error:
        await client.synthesize("Hello.", "phrase-1")
    assert "PRIVATE" not in str(error.value)
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_cancelled_tts_closes_remote_connection_without_returning_audio(monkeypatch):
    class HangingTtsSocket(FakeDuplexSocket):
        async def send(self, data):
            command = json.loads(data)
            if command["header"]["action"] == "finish-task":
                self.sent.append(data)
                return  # Simulate provider still synthesizing when the caller interrupts.
            await super().send(data)

    socket = HangingTtsSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    pending = asyncio.create_task(client.synthesize("Hello.", "phrase-1"))
    for _ in range(20):
        if len(socket.sent) == 3:
            break
        await asyncio.sleep(0)
    assert len(socket.sent) == 3
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert socket.closed and not client.jobs


class IncrementalTtsSocket(FakeDuplexSocket):
    """Labeled provider fixture holds completion until the test supplies it."""

    async def send(self, data):
        command = json.loads(data)
        if command["header"]["action"] == "finish-task":
            self.sent.append(data)
            self.incoming.put_nowait(b"\x01")
            self.incoming.put_nowait(b"\x00\x02\x00")
            return
        await super().send(data)


@pytest.mark.asyncio
async def test_tts_yields_aligned_pcm_before_provider_completes(monkeypatch):
    socket = IncrementalTtsSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = client.stream_synthesize("Hello.", "phrase-1")
    first = await asyncio.wait_for(anext(stream), timeout=1)
    assert first == b"\x01\x00\x02\x00"
    assert not socket.closed and "phrase-1" in client.jobs
    assert socket.incoming.empty()  # No task-finished event was required for first audio.
    socket.incoming.put_nowait(b"\x03\x00")
    assert await anext(stream) == b"\x03\x00"
    socket.event("task-finished")
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    await client.close()
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_closing_partially_consumed_tts_stops_remote_generation(monkeypatch):
    socket = IncrementalTtsSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = client.stream_synthesize("Hello.", "phrase-1")
    assert await anext(stream)
    await stream.aclose()
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_streaming_tts_rejects_an_incomplete_pcm16_sample(monkeypatch):
    socket = IncrementalTtsSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = client.stream_synthesize("Hello.", "phrase-1")
    assert await anext(stream)
    socket.incoming.put_nowait(b"\x03")
    socket.event("task-finished")
    with pytest.raises(QwenSpeechError, match="Invalid synthesized PCM16"):
        await anext(stream)
    assert socket.closed and not client.jobs


@pytest.mark.asyncio
async def test_streaming_tts_enforces_total_audio_bound_after_first_chunk(monkeypatch):
    socket = IncrementalTtsSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = client.stream_synthesize("Hello.", "phrase-1")
    assert await anext(stream)
    socket.incoming.put_nowait(bytes(24000 * 2 * 30))
    with pytest.raises(QwenSpeechError, match="Oversized"):
        await anext(stream)
    assert socket.closed and not client.jobs


class DelayedCloseSocket(FakeDuplexSocket):
    """Keep the transport handshake pending after native task completion."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.close_started = asyncio.Event()
        self.allow_close = asyncio.Event()

    async def close(self):
        self.close_started.set()
        await self.allow_close.wait()
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["asr", "tts"])
async def test_native_completion_returns_before_close_handshake_and_shutdown_drains_it(monkeypatch, kind):
    socket = DelayedCloseSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    if kind == "asr":
        stream = await client.start_stream("turn-1")
        result = await asyncio.wait_for(stream.finish(), timeout=1)
        assert result["text"] == "What are your hours?"
        # Compatibility callers close the stream in finally; this must stay fast.
        await asyncio.wait_for(stream.close(), timeout=1)
    else:
        stream = client.stream_synthesize("Hello.", "phrase-1")
        assert await anext(stream) == b"\x01\x00\x02\x00"
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(stream), timeout=1)
    await asyncio.wait_for(socket.close_started.wait(), timeout=1)
    assert not socket.closed and not client.jobs
    assert len(client._cleanup_tasks) == 1
    shutdown = asyncio.create_task(client.close())
    await asyncio.sleep(0)
    assert not shutdown.done()  # Shutdown owns the still-pending transport.
    socket.allow_close.set()
    await asyncio.wait_for(shutdown, timeout=1)
    assert socket.closed and not client._cleanup_tasks


@pytest.mark.asyncio
async def test_provider_failure_awaits_handshake_cleanup(monkeypatch):
    socket = DelayedCloseSocket(fail=True)
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    pending = asyncio.create_task(client.synthesize("Hello.", "phrase-1"))
    await asyncio.wait_for(socket.close_started.wait(), timeout=1)
    assert not pending.done() and not client.jobs
    socket.allow_close.set()
    with pytest.raises(QwenSpeechError, match="InvalidApiKey"):
        await asyncio.wait_for(pending, timeout=1)
    await client.close()
    assert socket.closed and not client._cleanup_tasks


@pytest.mark.asyncio
async def test_repeated_cancellation_keeps_socket_cleanup_owned_until_shutdown(monkeypatch):
    socket = DelayedCloseSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = await client.start_stream("turn-1")
    cleanup = asyncio.create_task(stream.close())
    await asyncio.wait_for(socket.close_started.wait(), timeout=1)
    cleanup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cleanup
    assert stream.receiver.done() and not client.jobs
    assert len(client._cleanup_tasks) == 1
    socket.allow_close.set()
    await asyncio.wait_for(client.close(), timeout=1)
    assert socket.closed and not client._cleanup_tasks


@pytest.mark.asyncio
async def test_cancellation_at_cleanup_capacity_still_owns_current_socket():
    client = QwenSpeechClient(settings())
    sockets = [DelayedCloseSocket() for _ in range(8)]
    for socket in sockets[:-1]:
        await client._close_transport(socket, defer=True)
    cleanup = asyncio.create_task(client._close_transport(sockets[-1], defer=True))
    await asyncio.wait_for(sockets[-1].close_started.wait(), timeout=1)
    assert not cleanup.done() and len(client._cleanup_tasks) == 8
    cleanup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cleanup
    assert len(client._cleanup_tasks) == 8
    for socket in sockets:
        socket.allow_close.set()
    await asyncio.wait_for(client.close(), timeout=1)
    assert all(socket.closed for socket in sockets)
    assert not client._cleanup_tasks


@pytest.mark.asyncio
async def test_english_pilot_hints_recognition_language_for_short_acknowledgments(monkeypatch):
    socket = FakeDuplexSocket()
    connect_fixture(monkeypatch, socket)
    client = QwenSpeechClient(settings())
    stream = await client.start_stream('english-ack')
    command = json.loads(socket.sent[0])
    assert command['payload']['parameters'].get('language_hints') == ['en']
    await stream.close()
    await client.close()
