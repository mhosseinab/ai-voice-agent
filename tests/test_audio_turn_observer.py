"""Observation-only scheduling with labeled fake audio inference, not a voice-quality test."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from voice_agent.audio_turn_observer import AudioTurnObserver


class FakeAnalyzer:
    """Controlled inference so real scheduling can be tested without model claims."""

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.inputs = []
        self.failure = False
        self.closed = False

    async def analyze(self, pcm):
        self.inputs.append(pcm)
        self.started.set()
        await self.release.wait()
        if self.failure:
            raise RuntimeError("Synthetic inference failure")
        return {"is_complete": True, "probability": .87, "inference_ms": 12.0}

    async def close(self):
        self.closed = True


class FakeSession:
    """Only lifecycle/event boundaries are fake; observer scheduling is real."""

    def __init__(self):
        self.generation = 4
        self.ended = self.paused = self.muted = False
        self.settings = SimpleNamespace()
        self.events = []
        self.tasks = []

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.append(task)
        return task

    def emit(self, name, data):
        self.events.append((name, data))


def source(revision=2):
    return {"source_generation": 4, "revision": revision, "phase": "endpoint", "overlap": False}


async def settle(session):
    await asyncio.wait_for(asyncio.gather(*session.tasks), 1)


@pytest.mark.asyncio
async def test_blocked_observation_does_not_block_controller_or_queue_more_inference():
    session, analyzer = FakeSession(), FakeAnalyzer()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    observer.observe(b"\x00\x01" * 320, source())
    await asyncio.wait_for(analyzer.started.wait(), 1)

    # The response controller can proceed while the acoustic model remains blocked.
    proceeded = asyncio.Event()
    async def controller():
        proceeded.set()
    await asyncio.wait_for(controller(), .1)
    assert proceeded.is_set() and not analyzer.release.is_set()
    for revision in range(3, 20):
        observer.observe(b"\x00\x02" * 320, source(revision))
    analyzer.release.set()
    await settle(session)
    assert len(analyzer.inputs) == 1, "Busy observation must drop work rather than queue inference"
    assert session.generation == 4, "Observation must not advance the live generation"
    assert all(name == "turn.audio.observation" for name, _ in session.events)
    observation = session.events[-1][1]
    assert observation["observation_only"] is True
    assert observation["status"] == "available"
    assert observation["is_complete"] is True and observation["probability"] == .87
    assert observation["source_generation"] == 4 and observation["revision"] == 2
    await observer.close()


@pytest.mark.asyncio
async def test_stale_generation_is_recorded_as_stale_and_never_changes_live_state():
    session, analyzer = FakeSession(), FakeAnalyzer()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    observer.observe(b"\x00\x01" * 320, source())
    await asyncio.wait_for(analyzer.started.wait(), 1)
    session.generation = 5
    analyzer.release.set()
    await settle(session)
    observation = session.events[-1][1]
    assert observation["current"] is False
    assert observation["source_generation"] == 4
    assert session.generation == 5
    await observer.close()


@pytest.mark.asyncio
async def test_resumed_speech_invalidates_audio_snapshot_without_changing_generation():
    session, analyzer = FakeSession(), FakeAnalyzer()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    capture = SimpleNamespace(voice_revision=8)
    observer.observe(b"\x00\x01" * 320, source(), current=lambda: capture.voice_revision == 8)
    await asyncio.wait_for(analyzer.started.wait(), 1)
    capture.voice_revision += 1
    analyzer.release.set()
    await settle(session)
    assert session.events[-1][1]["current"] is False
    assert session.generation == 4
    await observer.close()


@pytest.mark.asyncio
async def test_inference_failure_preserves_null_evidence_and_caller_control():
    session, analyzer = FakeSession(), FakeAnalyzer()
    analyzer.failure = True
    analyzer.release.set()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    observer.observe(b"\x00\x01" * 320, source())
    await settle(session)
    observation = session.events[-1][1]
    assert observation["status"] == "unavailable"
    assert observation["probability"] is None and observation["is_complete"] is None
    assert observation["observation_only"] is True
    assert session.generation == 4
    await observer.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_probability", [True, float("nan"), 1.01])
async def test_invalid_probability_never_becomes_acoustic_evidence(invalid_probability):
    session = FakeSession()

    class InvalidAnalyzer(FakeAnalyzer):
        async def analyze(self, pcm):
            return {"is_complete": True, "probability": invalid_probability, "inference_ms": 1.0}

    observer = AudioTurnObserver(session, analyzer=InvalidAnalyzer())
    observer.observe(b"\x00\x01" * 320, source())
    await settle(session)
    observation = session.events[-1][1]
    assert observation["status"] == "unavailable"
    assert observation["probability"] is None and observation["is_complete"] is None
    await observer.close()


@pytest.mark.asyncio
async def test_observer_passes_only_latest_eight_seconds_without_persisting_pcm():
    session, analyzer = FakeSession(), FakeAnalyzer()
    analyzer.release.set()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    pcm = b"\x00\x01" * (16000 * 3) + b"\x00\x02" * (16000 * 8)
    observer.observe(pcm, source())
    await settle(session)
    assert analyzer.inputs == [pcm[-16000 * 2 * 8:]]
    assert all(not isinstance(value, bytes) for _, data in session.events for value in data.values())
    await observer.close()


@pytest.mark.asyncio
async def test_close_cancels_observation_and_rejects_subsequent_work():
    session, analyzer = FakeSession(), FakeAnalyzer()
    observer = AudioTurnObserver(session, analyzer=analyzer)
    observer.observe(b"\x00\x01" * 320, source())
    await asyncio.wait_for(analyzer.started.wait(), 1)
    await asyncio.wait_for(observer.close(), .2)
    observer.observe(b"\x00\x02" * 320, source())
    await asyncio.sleep(0)
    assert len(analyzer.inputs) == 1
    assert analyzer.closed
    assert not session.events, "Shutdown must not publish an available judgment after cancellation"
