"""Real Pipecat bridge with an explicitly fake streaming provider, never live API evidence."""
from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from pipecat.frames.frames import InputAudioRawFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame

from voice_agent.config import Settings
from voice_agent.engine import SessionManager
from voice_agent.pipeline import AudioPipeline
from voice_agent.speech import Waveform
from voice_agent.store import Store


class FakeRemoteASR:
    """A remote operation may finish after local cancellation; it must remain gated."""

    def __init__(self):
        self.sent = []
        self.packet_received = asyncio.Event()
        self.finishing = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = asyncio.Event()

    async def send(self, pcm):
        self.sent.append(pcm)
        self.packet_received.set()

    async def finish(self):
        self.finishing.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            # Deliberately model an already-running provider operation completing late.
            await self.release.wait()
        return {"text": "What services do you offer?"}

    async def close(self):
        self.closed.set()


class FakeSpeech:
    def __init__(self):
        self.asr = FakeRemoteASR()
        self.started = asyncio.Event()

    async def start_stream(self, job):
        self.started.set()
        return self.asr

    async def synthesize(self, text, job):
        return Waveform(bytes(960), 24000, 1)

    async def cancel(self, job):
        pass

    async def close(self):
        pass


class FakeDecisions:
    async def decide_transcript(self, text, turn, context):
        return {"status": "unavailable", "evidence": None, "frustration_score": None,
                "frustration_value": None, "style": "neutral_concise", "playful_allowed": False,
                "source_turn": turn, "age_ms": 0, "input_tokens": 0}

    async def close(self):
        pass


class FakeConversation:
    def __init__(self):
        self.inputs = []
        self.called = asyncio.Event()

    async def run_conversation(self, text, context, deps, cancellation, usage):
        self.inputs.append(text)
        self.called.set()
        yield "We offer website design."


@pytest_asyncio.fixture
async def capture():
    settings = Settings(_env_file=None, mode="live", speech_provider="qwen", gpu_hourly_usd=0)
    store = Store(":memory:")
    speech, conversation = FakeSpeech(), FakeConversation()
    manager = SessionManager(settings, store, speech, FakeDecisions(), conversation)
    session = await manager.create()
    session.capture_enabled = True
    pipeline = AudioPipeline(session)
    session.pipeline = pipeline
    await pipeline.start()
    try:
        yield session, pipeline, speech, conversation
    finally:
        speech.asr.release.set()
        await manager.close()
        store.close()


def frame(value=1):
    # Low-volume deterministic PCM avoids unintended Silero speech transitions.
    return InputAudioRawFrame(bytes([value, 0]) * 320, 16000, 1)


async def begin_capture(pipeline, speech):
    await pipeline.feed(frame(1))
    await pipeline.feed(frame(2))
    await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await asyncio.wait_for(speech.started.wait(), 2)
    await pipeline.feed(frame(3))
    await asyncio.wait_for(speech.asr.packet_received.wait(), 2)


async def end_capture(pipeline, speech):
    await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
    await pipeline.feed(frame())  # Ordered frame processing barrier.
    await asyncio.wait_for(speech.asr.finishing.wait(), 2)


@pytest.mark.asyncio
async def test_audio_reaches_streaming_asr_before_vad_stop_and_final_starts_real_turn_path(capture):
    session, pipeline, speech, conversation = capture
    await begin_capture(pipeline, speech)
    assert speech.asr.sent
    assert b"".join(speech.asr.sent).startswith(bytes([1, 0]) * 320 + bytes([2, 0]) * 320)
    assert not speech.asr.finishing.is_set()
    assert conversation.inputs == []
    await end_capture(pipeline, speech)
    speech.asr.release.set()
    await asyncio.wait_for(conversation.called.wait(), 2)
    await asyncio.wait_for(speech.asr.closed.wait(), 2)
    await asyncio.wait_for(session.turn_task, 2)
    assert conversation.inputs == ["What services do you offer?"]
    events = session.manager.store.events_since(session.id)
    transcripts = [e for e in events if e["event_type"] == "transcript.final"]
    assert len(transcripts) == 1 and transcripts[0]["data"]["simulated"] is False
    assert any(e["event_type"] == "assistant.phrase.ready" for e in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalidate", ["pause", "generation", "mute"])
async def test_late_provider_transcript_cannot_start_turn_after_capture_is_invalidated(capture, invalidate):
    session, pipeline, speech, conversation = capture
    await begin_capture(pipeline, speech)
    await end_capture(pipeline, speech)
    generation = session.generation
    if invalidate == "mute":
        session.muted = True
    else:
        await session.interrupt("test_capture_invalidated", pause=invalidate == "pause")
        assert session.generation > generation
    speech.asr.release.set()
    await asyncio.wait_for(speech.asr.closed.wait(), 2)
    assert conversation.inputs == []
    assert session.turn == 0
    assert not any(e["event_type"] == "transcript.final" for e in session.manager.store.events_since(session.id))


@pytest.mark.asyncio
async def test_pipeline_reset_closes_open_provider_and_discards_partial_capture(capture):
    _, pipeline, speech, conversation = capture
    await begin_capture(pipeline, speech)
    await asyncio.wait_for(pipeline.reset_capture(), 5)
    assert speech.asr.closed.is_set()
    assert conversation.inputs == []
    assert not pipeline.bridge.speaking and pipeline.bridge.live_task is None


@pytest.mark.asyncio
async def test_unclassified_overlap_does_not_cancel_a_playing_statement(capture):
    from voice_agent.engine import Phrase
    session, pipeline, speech, conversation = capture
    session.state = 'speaking'
    session.phrases[(session.generation, 1)] = Phrase(
        1, session.generation, 1, 'We offer website design.', 24000, 24000,
        played=480, status='playing', audio_complete=False,
    )
    generation = session.generation
    await begin_capture(pipeline, speech)
    assert session.generation == generation
    assert conversation.inputs == []
    assert any(e['event_type'] == 'turn.candidate' for e in session.manager.store.events_since(session.id))


@pytest.mark.asyncio
async def test_completed_agent_question_is_context_for_the_next_caller_turn(capture):
    from voice_agent.engine import Phrase
    session, pipeline, speech, _ = capture
    session.phrases[(session.generation, 1)] = Phrase(
        1, session.generation, 1, 'Which service are you interested in?', 24000, 24000,
        played=24000, status='heard',
    )
    await begin_capture(pipeline, speech)
    context = pipeline.bridge.capture_turn.context
    assert context.awaiting_answer
    assert context.assistant_text == 'Which service are you interested in?'


@pytest.mark.asyncio
async def test_rendering_filler_also_supplies_acknowledgment_context(capture):
    from voice_agent.engine import Phrase
    session, pipeline, speech, _ = capture
    session.state = 'thinking'
    session.phrases[(session.generation, 0xFFFFFFFF)] = Phrase(
        0xFFFFFFFF, session.generation, 1, 'One moment.', 24000, 24000,
        played=480, kind='filler',
    )
    generation = session.generation
    await begin_capture(pipeline, speech)
    assert session.generation == generation
    assert pipeline.bridge.capture_turn.context.agent_speaking
    assert pipeline.bridge.capture_turn.context.assistant_text == 'One moment.'
