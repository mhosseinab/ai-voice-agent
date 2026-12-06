"""Singapore DashScope duplex speech; caller PCM stays in bounded memory only."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
import uuid
from collections.abc import AsyncIterator

from websockets.asyncio.client import connect

from .speech import Waveform


class QwenSpeechError(RuntimeError):
    """A provider failure without provider bodies, credentials or caller content."""


def _event(message: str, task_id: str) -> dict:
    try:
        event = json.loads(message)
        header = event["header"]
        if not isinstance(header, dict) or header.get("task_id") != task_id:
            raise ValueError("Mismatched task")
        if header.get("event") in {"task-failed", "error"}:
            code = str(header.get("error_code", "provider_error"))
            safe_code = re.sub(r"[^a-zA-Z0-9_.-]", "_", code)[:80]
            raise QwenSpeechError(f"Qwen speech task failed ({safe_code})")
        return event
    except (ValueError, KeyError, TypeError) as exc:
        raise QwenSpeechError("Invalid Qwen speech event") from exc


async def _command(ws, task_id: str, action: str, payload: dict) -> None:
    await asyncio.wait_for(ws.send(json.dumps({
        "header": {"action": action, "task_id": task_id, "streaming": "duplex"},
        "payload": payload,
    })), timeout=5)


async def _started(ws, task_id: str) -> None:
    message = await asyncio.wait_for(ws.recv(), timeout=10)
    if not isinstance(message, str) or _event(message, task_id)["header"].get("event") != "task-started":
        raise QwenSpeechError("Qwen speech task did not start")


class RecognitionStream:
    """Send microphone frames while receiving interim/final results concurrently."""

    def __init__(self, ws, task_id: str, max_seconds: int, on_close, close_transport):
        self.ws = ws
        self.task_id = task_id
        self.max_bytes = max_seconds * 32000
        self.sent_bytes = 0
        self.started = time.monotonic()
        self.sentences: dict[str, str] = {}
        self.latest_text = ""
        self.usage: dict = {}
        self.closed = False
        self.finishing = False
        self._on_close = on_close
        self._close_transport = close_transport
        self.receiver = asyncio.create_task(self._receive())

    async def _receive(self):
        while True:
            message = await asyncio.wait_for(self.ws.recv(), timeout=40)
            if not isinstance(message, str):
                raise QwenSpeechError("Unexpected binary ASR result")
            event = _event(message, self.task_id)
            kind = event["header"].get("event")
            payload = event.get("payload") or {}
            if isinstance(payload.get("usage"), dict):
                self.usage.update(payload["usage"])
            if kind == "result-generated":
                sentence = (payload.get("output") or {}).get("sentence") or {}
                text = sentence.get("text")
                final = sentence.get("sentence_end") is True
                has_text = isinstance(text, str) and text.strip() and not sentence.get("heartbeat")
                if has_text:
                    if len(text) > 10000:
                        raise QwenSpeechError("Oversized ASR transcript")
                    self.latest_text = text.strip()
                if final and has_text:
                    index = sentence.get("sentence_id", sentence.get("begin_time", len(self.sentences)))
                    self.sentences[str(index)] = text.strip()
                    if sum(len(value) for value in self.sentences.values()) > 10000:
                        raise QwenSpeechError("Oversized ASR transcript")
            elif kind == "task-finished":
                return

    async def send(self, pcm: bytes) -> None:
        if self.closed or self.finishing:
            raise QwenSpeechError("Recognition stream is closed")
        if not pcm or len(pcm) % 2:
            raise ValueError("ASR requires nonempty PCM16 samples")
        if self.receiver.done():
            await self.receiver
            raise QwenSpeechError("Recognition ended before input finished")
        self.sent_bytes += len(pcm)
        if self.sent_bytes > self.max_bytes:
            raise QwenSpeechError("ASR input exceeds the utterance limit")
        await asyncio.wait_for(self.ws.send(pcm), timeout=5)

    async def finish(self) -> dict:
        if self.closed or self.finishing:
            raise QwenSpeechError("Recognition stream is closed")
        self.finishing = True
        completed = False
        try:
            if not self.receiver.done():
                await _command(self.ws, self.task_id, "finish-task", {"input": {}})
            await asyncio.wait_for(self.receiver, timeout=15)
            completed = True
            return {"text": " ".join(self.sentences.values()), "usage": self.usage,
                    "processing_ms": (time.monotonic() - self.started) * 1000}
        finally:
            await self.close(native_completed=completed)

    async def close(self, *, native_completed: bool = False) -> None:
        if self.closed:
            return
        self.closed = True
        self._on_close()
        self.receiver.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self.receiver
        await self._close_transport(self.ws, defer=native_completed)


class QwenSpeechClient:
    def __init__(self, settings):
        self.settings = settings
        self.jobs: dict[str, object] = {}
        self._cleanup_tasks: set[asyncio.Task] = set()

    async def _close_transport(self, ws, *, defer: bool = False) -> None:
        # close() waits for the remote handshake. Native task-finished already
        # establishes application EOF; don't withhold it behind transport teardown.
        # Each socket has close_timeout=2. Own this teardown before any await,
        # including capacity backpressure, so cancellation cannot orphan it.
        task = asyncio.create_task(ws.close())
        self._cleanup_tasks.add(task)

        def finished(done):
            self._cleanup_tasks.discard(done)
            if not done.cancelled():
                done.exception()  # Retrieve background failures without leaking provider details.

        task.add_done_callback(finished)
        if len(self._cleanup_tasks) >= 8:
            await asyncio.shield(asyncio.gather(*self._cleanup_tasks, return_exceptions=True))
        if not defer:
            # A second caller cancellation must not orphan socket teardown.
            await asyncio.shield(task)

    async def _connect(self):
        return await connect(
            self.settings.qwen_speech_ws_url,
            additional_headers={"Authorization": "Bearer " + self.settings.qwen_speech_api_key},
            proxy=None, compression=None, open_timeout=10, close_timeout=2,
            max_size=1024 * 1024, max_queue=8, write_limit=32768,
        )

    async def health(self):
        configured = bool(self.settings.qwen_speech_api_key and self.settings.qwen_speech_workspace_id)
        return {"ready": configured, "output_sample_rate": 24000, "provider": "qwen",
                "region": "ap-southeast-1", "readiness": "configured_not_provider_verified"}

    async def start_stream(self, job_id: str) -> RecognitionStream:
        ws = await self._connect()
        self.jobs[job_id] = ws
        task_id = str(uuid.uuid4())
        try:
            await _command(ws, task_id, "run-task", {
                "task_group": "audio", "task": "asr", "function": "recognition",
                "model": self.settings.qwen_asr_model,
                "parameters": {"format": "pcm", "sample_rate": 16000, "language_hints": ["en"]}, "input": {},
            })
            await _started(ws, task_id)
            stream = RecognitionStream(ws, task_id, self.settings.max_utterance_seconds,
                                       lambda: self.jobs.pop(job_id, None), self._close_transport)
            self.jobs[job_id] = stream
            return stream
        except BaseException:
            self.jobs.pop(job_id, None)
            await self._close_transport(ws)
            raise

    async def transcribe(self, pcm: bytes, job_id: str):
        """Compatibility for explicit provider proofs; live capture uses start_stream."""
        stream = await self.start_stream(job_id)
        try:
            for offset in range(0, len(pcm), 3200):
                await stream.send(pcm[offset:offset + 3200])
            return await stream.finish()
        finally:
            await stream.close()

    async def synthesize(self, text: str, job_id: str) -> Waveform:
        """Compatibility for consumers that require a complete, bounded waveform."""
        started = time.monotonic()
        pcm = bytearray()
        async for chunk in self.stream_synthesize(text, job_id):
            pcm.extend(chunk)
        return Waveform(bytes(pcm), 24000, (time.monotonic() - started) * 1000)

    async def stream_synthesize(self, text: str, job_id: str) -> AsyncIterator[bytes]:
        """Yield PCM16 samples as provider binary frames arrive, without phrase buffering.

        Every yielded chunk is mono 24 kHz little-endian PCM16. WebSocket fragment
        boundaries may split a sample; only that single pending byte is retained.
        Consumers that stop early must close this iterator (for example, with
        ``contextlib.aclosing``) so the provider connection closes immediately.
        """
        if not text.strip() or len(text) > 500:
            raise ValueError("TTS requires 1–500 characters")
        ws = await self._connect()
        self.jobs[job_id] = ws
        task_id = str(uuid.uuid4())
        total_bytes = 0
        pending_byte = b""
        completed = False
        try:
            async with asyncio.timeout(40):
                await _command(ws, task_id, "run-task", {
                    "task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
                    "model": self.settings.qwen_tts_model,
                    "parameters": {"text_type": "PlainText", "voice": self.settings.qwen_tts_voice,
                                   **({"language_hints": ["other"]} if getattr(self.settings, "language", "en") == "fa" else {}),
                                   "format": "pcm", "sample_rate": 24000}, "input": {},
                })
                await _started(ws, task_id)
                await _command(ws, task_id, "continue-task", {"input": {"text": text}})
                await _command(ws, task_id, "finish-task", {"input": {}})
                while True:
                    message = await ws.recv()
                    if isinstance(message, bytes):
                        total_bytes += len(message)
                        if total_bytes > 24000 * 2 * 30:
                            raise QwenSpeechError("Oversized synthesized phrase")
                        aligned = pending_byte + message
                        complete_bytes = len(aligned) - len(aligned) % 2
                        pending_byte = aligned[complete_bytes:]
                        if complete_bytes:
                            yield aligned[:complete_bytes]
                    elif _event(message, task_id)["header"].get("event") == "task-finished":
                        break
            if not total_bytes or pending_byte:
                raise QwenSpeechError("Invalid synthesized PCM16 waveform")
            completed = True
        finally:
            self.jobs.pop(job_id, None)
            await self._close_transport(ws, defer=completed)

    async def cancel(self, job_id: str):
        job = self.jobs.pop(job_id, None)
        if job:
            if isinstance(job, RecognitionStream):
                await job.close()
            else:
                await self._close_transport(job)

    async def close(self):
        jobs = list(self.jobs.values())
        self.jobs.clear()
        await asyncio.gather(*(
            job.close() if isinstance(job, RecognitionStream) else self._close_transport(job)
            for job in jobs
        ), return_exceptions=True)
        if self._cleanup_tasks:
            await asyncio.gather(*self._cleanup_tasks, return_exceptions=True)
