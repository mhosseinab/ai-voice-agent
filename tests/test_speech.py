from __future__ import annotations

import asyncio
import base64
import threading

import httpx
import numpy as np
import pytest

from speech_worker.app import create_app
from speech_worker.decision_native import unavailable
from speech_worker.runtime import JobCancelled, SpeechRuntime, WorkerBusy, float_to_pcm, validate_phrase
from speech_worker.settings import WorkerSettings


class ControlledModels:
    def __init__(self, settings):
        self.output_sample_rate = 24000
        self.metrics = {}
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.block = False

    def load_and_warm(self):
        pass

    def synthesize(self, text):
        self.calls.append(text)
        self.started.set()
        if self.block:
            self.release.wait(3)
        return {"pcm": b"\x00\x00" * 240, "sample_rate": self.output_sample_rate, "processing_ms": 1}

    def transcribe(self, pcm):
        return {"text": "test transcript", "language": "en", "duration_ms": len(pcm) / 32, "processing_ms": 1}


class NoDecisionProvider:
    configured = False

    async def decide_audio(self, pcm, sample_rate, turn_id, context):
        return unavailable(turn_id, "test_provider_unavailable")

    async def close(self):
        pass


async def make_runtime(queue_size=2):
    settings = WorkerSettings(speech_worker_token="test-worker-token-at-least-24-chars", max_queued_jobs=queue_size)
    runtime = SpeechRuntime(settings, model_factory=ControlledModels)
    await runtime.start()
    await runtime._warm_task
    return settings, runtime


def test_pcm_conversion_clips_and_preserves_signed_little_endian():
    pcm = float_to_pcm(np.array([-2., -.5, 0, .5, 2.]))
    samples = np.frombuffer(pcm, dtype="<i2")
    assert samples.tolist() == [-32768, -16384, 0, 16384, 32767]
    with pytest.raises(ValueError):
        float_to_pcm([float("nan")])


@pytest.mark.parametrize("text", ["", "[cry] oh", "[laugh]", "[laugh] [chuckle] hello", "Broken [tag", "x" * 401])
def test_tts_rejects_unapproved_tags_and_unbounded_phrases(text):
    with pytest.raises(ValueError):
        validate_phrase(text)


@pytest.mark.asyncio
async def test_running_cancellation_discards_result_and_serializes_following_job():
    _, runtime = await make_runtime()
    runtime.models.block = True
    first = asyncio.create_task(runtime.submit("first", "synthesize", "first phrase"))
    await asyncio.to_thread(runtime.models.started.wait, 1)
    cancellation = runtime.cancel("first")
    assert cancellation["inference_may_still_be_running"]
    with pytest.raises(JobCancelled):
        await first
    second = asyncio.create_task(runtime.submit("second", "synthesize", "second phrase"))
    await asyncio.sleep(.01)
    assert runtime.models.calls == ["first phrase"]
    runtime.models.release.set()
    result = await second
    assert result["sample_rate"] == 24000
    assert runtime.models.calls == ["first phrase", "second phrase"]
    await runtime.close()


@pytest.mark.asyncio
async def test_queued_cancellation_never_enters_model_and_queue_is_bounded():
    _, runtime = await make_runtime(queue_size=1)
    runtime.models.block = True
    first = asyncio.create_task(runtime.submit("first", "synthesize", "first"))
    await asyncio.to_thread(runtime.models.started.wait, 1)
    queued = asyncio.create_task(runtime.submit("queued", "synthesize", "must never run"))
    await asyncio.sleep(0)
    with pytest.raises(WorkerBusy):
        await runtime.submit("overflow", "synthesize", "overflow")
    runtime.cancel("queued")
    with pytest.raises(JobCancelled):
        await queued
    runtime.models.release.set()
    await first
    await runtime.queue.join()
    assert runtime.models.calls == ["first"]
    runtime.cancel("arrives-later")
    with pytest.raises(JobCancelled):
        await runtime.submit("arrives-later", "synthesize", "late")
    await runtime.close()


@pytest.mark.asyncio
async def test_http_auth_input_bounds_actual_output_rate_and_decision_degradation():
    settings, runtime = await make_runtime()
    app = create_app(settings, runtime, NoDecisionProvider())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://worker") as client:
        assert (await client.get("/health/ready")).status_code == 401
        client.headers["Authorization"] = "Bearer " + settings.token
        assert (await client.get("/health/ready")).json()["output_sample_rate"] == 24000
        result = await client.post("/synthesize", json={"job_id": "hello", "text": "Hello there."})
        assert result.status_code == 200
        assert result.headers["X-Sample-Rate"] == "24000"
        assert result.headers["X-Audio-Format"] == "pcm_s16le_mono"
        assert (await client.post("/synthesize", json={"job_id": "bad", "text": "[cry] Hello"})).status_code == 422
        assert (await client.post("/transcribe", headers={"X-Job-Id": "bad", "X-Sample-Rate": "48000"}, content=bytes(640))).status_code == 422
        assert (await client.post("/transcribe", headers={"X-Job-Id": "odd"}, content=b"x")).status_code == 422
        oversized = await client.post("/transcribe", headers={"X-Job-Id": "large"}, content=bytes(32_000 * 31))
        assert oversized.status_code == 413
        decision = await client.post("/decide", json={"pcm_base64": base64.b64encode(bytes(32000)).decode(), "sample_rate": 16000, "turn_id": 2, "context": []})
        assert decision.status_code == 200
        assert decision.json()["frustration_score"] is None
    await runtime.close()
