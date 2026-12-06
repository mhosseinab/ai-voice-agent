from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.frames.frames import InputAudioRawFrame, OutputAudioRawFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame

from voice_agent.pipeline import AudioPipeline, BrowserFrameSerializer
from voice_agent.protocol import AudioPacket, pack_audio, unpack_audio


class SessionProbe:
    def __init__(self):
        self.settings = SimpleNamespace(vad_start_seconds=.16, vad_stop_seconds=.6, max_utterance_seconds=1)
        self.output_sample_rate = 24000
        self.capture_enabled = True
        self.muted = False
        self.paused = False
        self.started = asyncio.Event()
        self.received = asyncio.Event()
        self.utterances = []
        self.events = []

    def emit(self, event_type, data):
        self.events.append((event_type, data))

    async def user_speech_started(self):
        self.started.set()

    async def receive_utterance(self, pcm):
        self.utterances.append(pcm)
        self.received.set()


def input_frame(byte=0):
    return InputAudioRawFrame(bytes([byte, 0]) * 320, 16000, 1)


@pytest.mark.asyncio
async def test_custom_pipecat_serializer_roundtrips_protocol_and_rejects_bad_browser_packets():
    serializer = BrowserFrameSerializer()
    packet = AudioPacket(kind=1, generation=2, phrase=0, sequence=3, sample_offset=960, sample_rate=16000, pcm=bytes(640))
    frame = await serializer.deserialize(pack_audio(packet))
    assert isinstance(frame, InputAudioRawFrame)
    assert frame.metadata["packet"] == packet
    output_packet = AudioPacket(kind=2, generation=5, phrase=3, sequence=1, sample_offset=480, sample_rate=24000, pcm=bytes(960), flags=1)
    output = OutputAudioRawFrame(output_packet.pcm, output_packet.sample_rate, 1)
    output.metadata["packet"] = output_packet
    assert unpack_audio(await serializer.serialize(output)) == output_packet
    with pytest.raises(ValueError):
        await serializer.deserialize("a text frame")
    with pytest.raises(ValueError):
        await serializer.deserialize(pack_audio(output_packet))
    short = AudioPacket(kind=1, generation=2, phrase=0, sequence=3, sample_offset=960, sample_rate=16000, pcm=bytes(20))
    with pytest.raises(ValueError):
        await serializer.deserialize(pack_audio(short))


@pytest.mark.asyncio
async def test_real_pipecat_silero_pipeline_accepts_silence_and_shuts_down_bounded():
    session = SessionProbe()
    pipeline = AudioPipeline(session)
    try:
        await asyncio.wait_for(pipeline.start(), 5)
        for _ in range(8):
            await asyncio.wait_for(pipeline.feed(input_frame()), 3)
        assert not session.started.is_set()
        assert not session.utterances
    finally:
        await asyncio.wait_for(pipeline.close(), 5)
    assert pipeline.task is None


@pytest.mark.asyncio
async def test_real_pipecat_bridge_preserves_preroll_and_drops_overlong_utterances():
    session = SessionProbe()
    pipeline = AudioPipeline(session)
    try:
        await pipeline.start()
        for _ in range(4):
            await pipeline.feed(input_frame(1))
        await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.wait_for(session.started.wait(), 2)
        for _ in range(4):
            await pipeline.feed(input_frame(2))
        await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
        await asyncio.wait_for(session.received.wait(), 2)
        assert session.utterances == [bytes([1, 0]) * 1280 + bytes([2, 0]) * 1280]
        session.started.clear()
        session.received.clear()
        await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.wait_for(session.started.wait(), 2)
        for _ in range(60):
            await pipeline.feed(input_frame())
        await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
        # A following data frame acts as an ordered processing barrier.
        await pipeline.feed(input_frame())
        assert len(session.utterances) == 1
        assert sum(data.get("code") == "utterance_too_long" for _, data in session.events) == 1
    finally:
        await asyncio.wait_for(pipeline.close(), 5)


@pytest.mark.asyncio
async def test_capture_reset_discards_partial_speech_and_muted_input():
    session = SessionProbe()
    pipeline = AudioPipeline(session)
    try:
        await pipeline.start()
        await pipeline.feed(input_frame(3))
        await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
        await asyncio.wait_for(session.started.wait(), 2)
        await pipeline.feed(input_frame(4))
        await pipeline.reset_capture()
        session.muted = True
        await pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
        await pipeline.feed(input_frame(5))
        await pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
        await pipeline.feed(input_frame())
        assert not session.utterances
    finally:
        await asyncio.wait_for(pipeline.close(), 5)
