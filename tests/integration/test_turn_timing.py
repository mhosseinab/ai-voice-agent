"""Real Pipecat lifecycle with labeled fake session/ASR; no live provider evidence."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pipecat.frames.frames import InputAudioRawFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame

from voice_agent.pipeline import AudioPipeline, unfinished_transcript


class FakeASR:
    def __init__(self):
        self.latest_text = ""
        self.sent = []
        self.finished = asyncio.Event()
        self.closed = asyncio.Event()

    async def send(self, pcm):
        self.sent.append(pcm)

    async def finish(self):
        self.finished.set()
        return {"text": self.latest_text}

    async def close(self):
        self.closed.set()


class FakeSession:
    """Only records bridge effects; it does not simulate conversation/model behavior."""

    def __init__(self):
        self.settings = SimpleNamespace(
            speech_provider="qwen", vad_start_seconds=0.2, vad_stop_seconds=0.6,
            unfinished_turn_wait_seconds=0.8, max_utterance_seconds=30,
        )
        self.id = "turn-timing"
        self.generation = 0
        self.capture_enabled = True
        self.muted = self.paused = self.ended = False
        self.output_sample_rate = 24000
        self.asr = FakeASR()
        self.starts = 0
        self.speech_starts = 0
        self.events = []
        self.transcripts = []
        self.tasks = []
        self.stream_started = asyncio.Event()
        self.manager = SimpleNamespace(speech=self)

    async def start_stream(self, job):
        self.starts += 1
        self.stream_started.set()
        return self.asr

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task

    def emit(self, name, data):
        self.events.append((name, data))

    async def user_speech_started(self):
        self.speech_starts += 1
        self.generation += 1

    async def receive_transcript(self, text, generation, latency):
        self.transcripts.append((text, generation))


@pytest_asyncio.fixture
async def timing_capture():
    session = FakeSession()
    pipeline = AudioPipeline(session)
    await pipeline.start()
    try:
        yield session, pipeline
    finally:
        await pipeline.close()
        for task in session.tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*session.tasks, return_exceptions=True)


def audio(value):
    # Low-volume PCM keeps the real Silero processor from adding speech transitions.
    return InputAudioRawFrame(bytes([value, 0]) * 320, 16000, 1)


async def begin(session, pipeline):
    await pipeline.feed(audio(1))
    await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await pipeline.feed(audio(2))  # Ordered processing barrier.
    await asyncio.wait_for(session.stream_started.wait(), 2)


async def pause(pipeline):
    await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
    await pipeline.feed(audio(3))  # Also captures the first packet of endpoint grace.


def hold_grace_timer(monkeypatch, bridge):
    """Control only elapsed time: slow CI/Silero startup cannot expire the resume window."""
    release = asyncio.Event()

    async def finish_after_pause(delay):
        await release.wait()
        bridge.endpoint_task = None
        await bridge.finish_utterance()

    monkeypatch.setattr(bridge, "finish_after_pause", finish_after_pause)


@pytest.mark.parametrize("text", ["I need to", "My name is", "The booking, because", "I’d like"])
def test_unfinished_cues_get_bounded_endpoint_grace(text):
    assert unfinished_transcript(text)


@pytest.mark.parametrize("text", ["What services do you offer?", "My name is Jordan.", "Stop.", "", "Because of the weather."])
def test_complete_or_empty_transcript_is_not_held(text):
    assert not unfinished_transcript(text)


@pytest.mark.asyncio
async def test_complete_question_finishes_without_endpoint_grace(timing_capture):
    session, pipeline = timing_capture
    await begin(session, pipeline)
    session.asr.latest_text = "What services do you offer?"
    await pause(pipeline)
    await asyncio.wait_for(session.asr.closed.wait(), 2)
    assert pipeline.bridge.endpoint_task is None
    assert session.transcripts == [("What services do you offer?", 1)]
    assert not any(name == "speech.endpoint_wait" for name, _ in session.events)


@pytest.mark.asyncio
async def test_resumed_unfinished_question_preserves_pcm_and_single_asr(timing_capture, monkeypatch):
    session, pipeline = timing_capture
    hold_grace_timer(monkeypatch, pipeline.bridge)
    await begin(session, pipeline)
    session.asr.latest_text = "I need to"
    await pause(pipeline)
    grace = pipeline.bridge.endpoint_task
    assert grace is not None and not grace.done()
    assert not session.asr.finished.is_set()
    await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await pipeline.feed(audio(4))
    assert pipeline.bridge.endpoint_task is None
    assert session.starts == session.speech_starts == session.generation == 1
    assert not session.asr.finished.is_set()
    session.asr.latest_text = "I need to book a callback."
    await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
    await pipeline.feed(audio(5))
    await asyncio.wait_for(session.asr.closed.wait(), 2)
    assert b"".join(session.asr.sent) == b"".join(bytes([value, 0]) * 320 for value in (1, 2, 3, 4))
    assert session.transcripts == [("I need to book a callback.", 1)]
    assert [data for name, data in session.events if name == "speech.ended"] == [{"duration_ms": 80.0}]
    assert sum(name == "speech.continued" for name, _ in session.events) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["close", "reset_capture"])
async def test_stop_or_reset_cancels_pending_grace_without_finalizing(timing_capture, operation, monkeypatch):
    session, pipeline = timing_capture
    hold_grace_timer(monkeypatch, pipeline.bridge)
    await begin(session, pipeline)
    session.asr.latest_text = "My name is"
    await pause(pipeline)
    grace = pipeline.bridge.endpoint_task
    assert grace is not None
    await asyncio.wait_for(getattr(pipeline, operation)(), 5)
    await asyncio.gather(grace, return_exceptions=True)
    assert grace.cancelled()
    assert session.asr.closed.is_set()
    assert not session.asr.finished.is_set()
    assert session.transcripts == []
    assert not any(name == "speech.ended" for name, _ in session.events)


@pytest.mark.asyncio
async def test_unfinished_question_finalizes_when_actual_grace_timer_expires(timing_capture):
    session, pipeline = timing_capture
    session.settings.unfinished_turn_wait_seconds = 0.02
    await begin(session, pipeline)
    session.asr.latest_text = "I need to"
    await pause(pipeline)
    await asyncio.wait_for(session.asr.closed.wait(), 2)
    assert pipeline.bridge.endpoint_task is None
    assert session.transcripts == [("I need to", 1)]
    waits = [data for name, data in session.events if name == "speech.endpoint_wait"]
    assert waits == [{"reason": "unfinished_transcript", "extra_wait_ms": 20.0}]


def test_open_request_prefix_waits_without_delaying_a_complete_question():
    assert unfinished_transcript("I'm interested in")
    assert unfinished_transcript("Could you tell me")
    assert not unfinished_transcript("What are you interested in?")
