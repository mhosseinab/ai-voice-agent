"""Real Pipecat/session integration with labeled fake providers; no live speech claims."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pipecat.frames.frames import InputAudioRawFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection

from voice_agent.config import Settings
from voice_agent.audio_turn_observer import AudioTurnObserver
from voice_agent.engine import Phrase, SessionManager
from voice_agent.pipeline import AudioPipeline
from voice_agent.speech import Waveform
from voice_agent.store import Store


class FakeASR:
    """Controlled recognition, including a final response after cancellation."""

    def __init__(self):
        self.latest_text = ""
        self.sent = []
        self.finishing = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.closed = asyncio.Event()

    async def send(self, pcm):
        self.sent.append(pcm)

    async def finish(self):
        self.finishing.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            await self.release.wait()
        return {"text": self.latest_text}

    async def close(self):
        self.closed.set()


class FakeSpeech:
    def __init__(self):
        self.streams = []
        self.started = asyncio.Event()

    async def start_stream(self, job):
        stream = FakeASR()
        self.streams.append(stream)
        self.started.set()
        return stream

    async def synthesize(self, text, job):
        return Waveform(bytes(960), 24000, 1)

    async def cancel(self, job):
        pass

    async def close(self):
        pass


class FakeDecisions:
    """Controlled native System One envelopes; never a real model or classifier."""

    def __init__(self):
        self.endpoint = FakeEndpoint()
        self.turn_calls = []
        self.available = True
        self.overlap_choice = None
        self.block_text = None
        self.block_started = asyncio.Event()
        self.block_release = asyncio.Event()
        self.block_delivered = asyncio.Event()

    async def decide_transcript(self, text, turn, context):
        return {"status": "unavailable", "evidence": None, "frustration_score": None,
                "frustration_value": None, "style": "neutral_concise", "playful_allowed": False,
                "source_turn": turn, "age_ms": 0, "input_tokens": 0}

    async def decide_turn_taking(self, text, context, phase, generation, revision):
        self.turn_calls.append({"text": text, "context": dict(context), "phase": phase,
                                "source_generation": generation, "revision": revision})
        envelope = {"status": "available" if self.available else "unavailable",
                    "source_generation": generation, "revision": revision, "phase": phase,
                    "input_kind": "transcript", "input_tokens": 1, "usage_reported": True}
        if not self.available:
            return envelope
        if phase == "endpoint":
            self.endpoint.inputs.append({"text": text, "context": dict(context)})
            self.endpoint.called.set()
            await self.endpoint.release.wait()
            envelope["turn_complete"] = {"probability_yes": .95 if self.endpoint.complete else .1}
            return envelope
        # This is an explicit test fixture, not application inference. Even in a
        # question/confirmation context it can return "backchannel" so the app's
        # mandatory safety guard must protect answers independently of the model.
        choice = self.overlap_choice or ("interruption" if "wait" in text.lower() else "backchannel")
        envelope["overlap_intent"] = {"choice": choice, "confidence": .95,
            "probabilities": {name: .95 if name == choice else .025
                              for name in ("backchannel", "interruption", "unclear")}}
        if text == self.block_text:
            self.block_started.set()
            try:
                await self.block_release.wait()
            except asyncio.CancelledError:
                # A remote operation may still return after local cancellation.
                await self.block_release.wait()
            self.block_delivered.set()
        return envelope

    async def close(self):
        pass


class FakeConversation:
    def __init__(self):
        self.inputs = []
        self.contexts = []
        self.called = asyncio.Event()

    async def run_conversation(self, text, context, deps, cancellation, usage):
        self.inputs.append(text)
        self.contexts.append(context)
        self.called.set()
        yield "We offer website design."


class FakeEndpoint:
    """Controls the native endpoint answer and timing, never local audio inference."""

    def __init__(self, complete=True):
        self.complete = complete
        self.inputs = []
        self.called = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()


@pytest_asyncio.fixture
async def context_capture():
    settings = Settings(_env_file=None, mode="live", speech_provider="qwen", gpu_hourly_usd=0,
                        context_aware_turn_taking=True, response_filler_enabled=False)
    store = Store(":memory:")
    speech, conversation, decisions = FakeSpeech(), FakeConversation(), FakeDecisions()
    manager = SessionManager(settings, store, speech, decisions, conversation)
    session = await manager.create()
    session.capture_enabled = True
    pipeline = AudioPipeline(session)
    session.pipeline = pipeline
    await pipeline.start()
    endpoint = decisions.endpoint
    case = SimpleNamespace(session=session, pipeline=pipeline, speech=speech,
                           conversation=conversation, endpoint=endpoint, decisions=decisions)
    try:
        yield case
    finally:
        endpoint.release.set()
        decisions.block_release.set()
        for stream in speech.streams:
            stream.release.set()
        await manager.close()
        store.close()


def frame(value=1):
    # Low-volume deterministic PCM avoids adding unintended Silero transitions.
    return InputAudioRawFrame(bytes([value, 0]) * 320, 16000, 1)


def speaking_reply(case, text="We offer website design and brand identity."):
    session = case.session
    session.turn = 1
    phrase = Phrase(1, session.generation, 1, text, 24000, 240000,
                    played=2400, sent_samples=2400, status="playing", audio_complete=False)
    session.phrases[(session.generation, 1)] = phrase
    session.set_state("speaking")
    return phrase


def events(case, kind):
    return [e for e in case.session.manager.store.events_since(case.session.id) if e["event_type"] == kind]


async def wait_until(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(.005)
    await asyncio.wait_for(wait(), 2)


async def begin(case):
    await case.pipeline.feed(frame(1))
    await case.pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await case.pipeline.feed(frame(2))
    await asyncio.wait_for(case.speech.started.wait(), 2)
    return case.speech.streams[-1]


async def stop_vad(case, trailing_value=3):
    await case.pipeline.worker.queue_frame(VADUserStoppedSpeakingFrame())
    await case.pipeline.feed(frame(trailing_value))


@pytest.mark.asyncio
async def test_short_acknowledgment_during_statement_preserves_reply_and_generation(context_capture):
    case = context_capture
    phrase = speaking_reply(case)
    generation = case.session.generation
    stream = await begin(case)
    assert case.session.generation == generation  # VAD alone must not cancel a real reply.
    stream.latest_text = "Mm-hmm."
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert case.session.generation == generation
    assert case.session.state == "speaking" and phrase.status == "playing"
    assert case.conversation.inputs == []
    assert len(events(case, "speech.backchannel")) == 1
    assert any(call["phase"] == "overlap" for call in case.decisions.turn_calls)
    assert not events(case, "playback.clear")


@pytest.mark.asyncio
@pytest.mark.parametrize("overlap", [False, True])
async def test_shadow_audio_model_never_delays_native_endpoint_or_backchannel(context_capture, overlap):
    case = context_capture

    class BlockedAudioAnalyzer:
        """Deliberately blocked fake; tests integration scheduling, not inference."""

        def __init__(self):
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def analyze(self, pcm):
            self.started.set()
            await self.release.wait()
            return {"is_complete": True, "probability": .99, "inference_ms": 10.0}

        async def close(self):
            pass

    analyzer = BlockedAudioAnalyzer()
    observer = AudioTurnObserver(case.session, analyzer=analyzer)
    case.pipeline.bridge.audio_observer = observer
    if overlap:
        speaking_reply(case)
    stream = await begin(case)
    generation = case.session.generation
    stream.latest_text = "Mm-hmm." if overlap else "Tell me about your services."
    await stop_vad(case)
    await asyncio.wait_for(analyzer.started.wait(), 2)
    if overlap:
        await asyncio.wait_for(stream.closed.wait(), 2)
        assert len(events(case, "speech.backchannel")) == 1
        assert not case.conversation.inputs
        assert not events(case, "playback.clear")
        assert case.session.generation == generation
    else:
        await asyncio.wait_for(case.conversation.called.wait(), 2)
        assert case.conversation.inputs == ["Tell me about your services."]
        assert case.session.generation == generation + 1  # Ordinary reply generation only.
    assert not analyzer.release.is_set(), "Controller must proceed before acoustic inference completes"
    await observer.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("context", ["question", "callback"])
async def test_same_yes_is_not_discarded_when_answer_or_callback_confirmation_is_expected(context_capture, context):
    case = context_capture
    speaking_reply(case, "Would you like to hear about our services?" if context == "question" else "Please confirm your details.")
    if context == "callback":
        await case.session.callback("Alex Morgan", "alex@example.com", "a website")
        assert not case.session.pending_callback["readback_complete"]
    generation = case.session.generation
    stream = await begin(case)
    stream.latest_text = "Yes."
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert case.session.generation > generation
    assert case.conversation.inputs == ["Yes."]
    assert not events(case, "speech.backchannel")
    assert all(not c["callback_confirmation_authorized"] for c in case.conversation.contexts)
    completed_writes = [e for e in events(case, "tool.finished")
                        if e["data"].get("name") == "create_callback_request" and e["data"].get("status") == "succeeded"]
    assert completed_writes == []


@pytest.mark.asyncio
async def test_interim_correction_interrupts_without_losing_the_callers_recognition_stream(context_capture):
    case = context_capture
    speaking_reply(case)
    generation = case.session.generation
    stream = await begin(case)
    stream.latest_text = "Wait, I meant"
    await case.pipeline.feed(frame(4))
    await wait_until(lambda: case.session.generation > generation)
    assert len(case.speech.streams) == 1 and not stream.closed.is_set()
    stream.latest_text = "Wait, I meant your opening hours."
    await case.pipeline.feed(frame(5))
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert case.conversation.inputs == ["Wait, I meant your opening hours."]
    assert len(case.speech.streams) == 1
    assert b"".join(stream.sent).startswith(b"".join(bytes([n, 0]) * 320 for n in (1, 2, 4, 5)))
    assert events(case, "turn.interruption")


@pytest.mark.asyncio
async def test_sustained_unrecognized_overlap_yields_instead_of_talking_over_caller(context_capture):
    case = context_capture
    speaking_reply(case)
    generation = case.session.generation
    stream = await begin(case)
    assert stream.latest_text == ""
    case.session.settings.interruption_decision_seconds = .4
    # Voiced PCM exceeds the RMS gate; direct bridge injection keeps the real
    # Silero processor from introducing transitions into this controlled scenario.
    voiced = (1000).to_bytes(2, "little", signed=True) * 320
    for _ in range(15):
        await case.pipeline.bridge.process_frame(InputAudioRawFrame(voiced, 16000, 1), FrameDirection.DOWNSTREAM)
    await wait_until(lambda: case.session.generation > generation)
    assert events(case, "turn.interruption")
    assert not stream.closed.is_set()
    assert len(case.speech.streams) == 1


@pytest.mark.asyncio
async def test_semantically_incomplete_pause_resumes_one_stream_without_duplicating_pcm(context_capture):
    case = context_capture
    # Control only native decision timing so scheduling cannot consume the
    # pause interval before the explicit resumed speech frame arrives.
    case.endpoint.complete = False
    case.endpoint.release.clear()
    stream = await begin(case)
    generation = case.session.generation
    stream.latest_text = "Could you explain the process"
    await stop_vad(case)
    await asyncio.wait_for(case.endpoint.called.wait(), 2)
    assert not stream.finishing.is_set()
    await case.pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await case.pipeline.feed(frame(4))
    assert case.session.generation == generation
    assert len(case.speech.streams) == 1 and not stream.finishing.is_set()
    case.endpoint.complete = True
    case.endpoint.release.set()
    stream.latest_text = "Could you explain the process for a website?"
    await stop_vad(case, trailing_value=5)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert case.conversation.inputs == ["Could you explain the process for a website?"]
    # Endpoint inference keeps capturing while it runs, so the final trailing
    # frame is included exactly once as well.
    assert b"".join(stream.sent) == b"".join(bytes([n, 0]) * 320 for n in (1, 2, 3, 4, 5))


@pytest.mark.asyncio
@pytest.mark.parametrize("invalidate", ["mute", "reset"])
async def test_invalidated_overlap_drops_late_recognition_without_a_reply(context_capture, invalidate):
    case = context_capture
    speaking_reply(case)
    stream = await begin(case)
    stream.latest_text = "Mm-hmm."
    stream.release.clear()
    await stop_vad(case)
    await asyncio.wait_for(stream.finishing.wait(), 2)
    if invalidate == "mute":
        case.session.muted = True
        await case.session.interrupt("mute", pause=True)
    else:
        reset = asyncio.create_task(case.pipeline.reset_capture())
        await asyncio.sleep(0)
    stream.release.set()
    if invalidate == "reset":
        await asyncio.wait_for(reset, 5)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert case.conversation.inputs == []
    assert not events(case, "speech.backchannel")
    assert not events(case, "transcript.final")


@pytest.mark.asyncio
async def test_native_backchannel_choice_handles_acknowledgment_outside_old_vocabulary(context_capture):
    case = context_capture
    phrase = speaking_reply(case)
    case.decisions.overlap_choice = "backchannel"
    generation = case.session.generation
    stream = await begin(case)
    stream.latest_text = "That makes sense."
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert case.session.generation == generation and phrase.status == "playing"
    assert case.conversation.inputs == []
    assert len(events(case, "speech.backchannel")) == 1
    assert any(call["text"] == "That makes sense." for call in case.decisions.turn_calls)


@pytest.mark.asyncio
async def test_stale_native_interruption_cannot_clear_a_newer_transcript_revision(context_capture):
    case = context_capture
    speaking_reply(case)
    case.decisions.block_text = "Wait"
    generation = case.session.generation
    stream = await begin(case)
    stream.latest_text = "Wait"
    await case.pipeline.feed(frame(4))
    await asyncio.wait_for(case.decisions.block_started.wait(), 2)
    stream.latest_text = "Mm-hmm."
    await case.pipeline.feed(frame(5))
    case.decisions.block_release.set()
    await asyncio.wait_for(case.decisions.block_delivered.wait(), 2)
    await asyncio.sleep(.02)  # Let the late result reach the actual generation/revision gate.
    assert case.session.generation == generation
    assert not events(case, "playback.clear")
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert len(events(case, "speech.backchannel")) == 1
    assert case.conversation.inputs == []


@pytest.mark.asyncio
async def test_unavailable_native_decision_yields_conservatively_without_acknowledgment_heuristic(context_capture):
    case = context_capture
    speaking_reply(case)
    case.decisions.available = False
    generation = case.session.generation
    stream = await begin(case)
    stream.latest_text = "Mm-hmm."
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert case.session.generation > generation
    assert case.conversation.inputs == ["Mm-hmm."]
    assert not events(case, "speech.backchannel")


@pytest.mark.asyncio
async def test_endpoint_rechecks_newer_asr_text_before_committing_an_old_decision(context_capture):
    case = context_capture
    case.endpoint.release.clear()
    stream = await begin(case)
    stream.latest_text = "I'm interested"
    await stop_vad(case)
    await asyncio.wait_for(case.endpoint.called.wait(), 2)
    stream.latest_text = "I'm interested in"
    case.endpoint.complete = False
    case.endpoint.release.set()
    await wait_until(lambda: len(case.endpoint.inputs) == 2)
    assert case.endpoint.inputs[-1]['text'] == "I'm interested in"
    assert not stream.finishing.is_set()
    assert not case.conversation.inputs


@pytest.mark.asyncio
async def test_marginal_native_turn_completion_keeps_a_pause_open(context_capture):
    case = context_capture
    native = case.decisions.decide_turn_taking
    async def marginal(*args, **kwargs):
        result = await native(*args, **kwargs)
        result['turn_complete'] = {'probability_yes': .85}
        return result
    case.decisions.decide_turn_taking = marginal
    stream = await begin(case)
    stream.latest_text = "I'm interested"
    await stop_vad(case)
    await wait_until(lambda: bool(events(case, 'turn.endpoint')))
    assert events(case, 'turn.endpoint')[-1]['data']['complete'] is False
    assert not stream.finishing.is_set()


@pytest.mark.asyncio
async def test_endpoint_decision_can_start_in_quiet_audio_but_never_commit_before_vad_stop(context_capture):
    case = context_capture
    stream = await begin(case)
    stream.latest_text = 'What are your opening hours?'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await asyncio.wait_for(case.endpoint.called.wait(), 1)
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    assert not stream.finishing.is_set() and not case.conversation.inputs
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert len(case.endpoint.inputs) == 1


@pytest.mark.asyncio
async def test_incomplete_preview_preserves_the_full_pause_window(context_capture):
    case = context_capture
    case.endpoint.complete = False
    stream = await begin(case)
    stream.latest_text = "I'm interested in"
    for _ in range(9):
        await case.pipeline.feed(frame())
    await asyncio.wait_for(case.endpoint.called.wait(), 1)
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    await stop_vad(case)
    await wait_until(lambda: bool(events(case, 'turn.endpoint')))
    endpoint = events(case, 'turn.endpoint')[-1]['data']
    assert endpoint['complete'] is False and endpoint['extra_wait_ms'] >= 1500
    assert not stream.finishing.is_set()
    await case.pipeline.worker.queue_frame(VADUserStartedSpeakingFrame())
    await case.pipeline.feed(frame(4))
    assert len(case.speech.streams) == 1 and not stream.finishing.is_set()


@pytest.mark.asyncio
async def test_final_backchannel_reuses_matching_provisional_native_decision(context_capture):
    case = context_capture
    speaking_reply(case)
    stream = await begin(case)
    stream.latest_text = 'Mm-hmm.'
    await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert len(case.decisions.turn_calls) == 1
    assert events(case, 'speech.backchannel')
    assert events(case, 'turn.decision.reused')


@pytest.mark.asyncio
async def test_backchannel_does_not_replace_the_pending_answer_clock(context_capture):
    case = context_capture
    speaking_reply(case)
    case.session.last_end = 123.0
    case.session.metrics['endpoint_wait_ms'] = 456.0
    stream = await begin(case)
    stream.latest_text = 'Mm-hmm.'
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert events(case, 'speech.backchannel')
    assert case.session.last_end == 123.0
    assert case.session.metrics['endpoint_wait_ms'] == 456.0


@pytest.mark.asyncio
async def test_vad_stop_shares_the_pending_endpoint_request(context_capture):
    case = context_capture
    case.endpoint.release.clear()
    stream = await begin(case)
    stream.latest_text = 'What are your opening hours?'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await asyncio.wait_for(case.endpoint.called.wait(), 1)
    await stop_vad(case)
    assert len(case.endpoint.inputs) == 1 and not stream.finishing.is_set()
    case.endpoint.release.set()
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert len(case.endpoint.inputs) == 1
    assert events(case, 'turn.decision.reused')[-1]['data']['phase'] == 'endpoint'


@pytest.mark.asyncio
@pytest.mark.parametrize('changed_evidence', ['text', 'voice'])
async def test_completed_endpoint_preview_cannot_survive_new_caller_evidence(context_capture, changed_evidence):
    case = context_capture
    stream = await begin(case)
    stream.latest_text = 'What are your opening hours?'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    if changed_evidence == 'text':
        stream.latest_text = "I'm interested in"
    else:
        voiced = (1000).to_bytes(2, 'little', signed=True) * 320
        await case.pipeline.bridge.process_frame(InputAudioRawFrame(voiced, 16000, 1), FrameDirection.DOWNSTREAM)
    case.endpoint.complete = False
    await stop_vad(case)
    await wait_until(lambda: bool(events(case, 'turn.endpoint')))
    assert len(case.endpoint.inputs) == 2
    assert events(case, 'turn.endpoint')[-1]['data']['complete'] is False
    assert not stream.finishing.is_set() and not case.conversation.inputs
    assert not events(case, 'turn.decision.reused')


@pytest.mark.asyncio
@pytest.mark.parametrize('invalidate', ['mute', 'reset'])
async def test_late_cancelled_endpoint_preview_cannot_release_or_clear_a_turn(context_capture, invalidate):
    case = context_capture
    started, release, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    native = case.decisions.decide_turn_taking

    async def cancellation_resistant(text, context, phase, generation, revision):
        if phase != 'endpoint':
            return await native(text, context, phase, generation, revision)
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            # Provider work can complete after cancellation; the local gate owns safety.
            await release.wait()
        delivered.set()
        return {'status': 'available', 'source_generation': generation, 'revision': revision,
                'phase': phase, 'input_tokens': 1, 'turn_complete': {'probability_yes': .99}}

    case.decisions.decide_turn_taking = cancellation_resistant
    stream = await begin(case)
    stream.latest_text = 'What are your opening hours?'
    try:
        for _ in range(9):
            await case.pipeline.feed(frame())
        await asyncio.wait_for(started.wait(), 1)
        if invalidate == 'mute':
            case.session.muted = True
            await case.session.interrupt('mute', pause=True)
        else:
            await asyncio.wait_for(case.pipeline.reset_capture(), 3)
        clear_count = len(events(case, 'playback.clear'))
        release.set()
        await asyncio.wait_for(delivered.wait(), 1)
        await wait_until(lambda: bool(events(case, 'turn.decision')))
        assert events(case, 'turn.decision')[-1]['data']['current'] is False
        assert len(events(case, 'playback.clear')) == clear_count
        assert not events(case, 'turn.endpoint') and not events(case, 'transcript.final')
        assert not stream.finishing.is_set() and not case.conversation.inputs
    finally:
        release.set()


@pytest.mark.asyncio
async def test_final_question_mark_does_not_reuse_an_acknowledgment_preview(context_capture):
    case = context_capture
    speaking_reply(case)
    stream = await begin(case)
    stream.latest_text = 'Mm-hmm.'
    await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    stream.latest_text = 'Mm-hmm?'
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert len(case.decisions.turn_calls) == 2
    assert not events(case, 'turn.decision.reused')


@pytest.mark.asyncio
@pytest.mark.parametrize('context', ['question', 'callback'])
async def test_reused_acknowledgment_still_cannot_discard_an_expected_answer(context_capture, context):
    case = context_capture
    speaking_reply(case, 'Would you like website maintenance?' if context == 'question' else 'Please confirm your details.')
    if context == 'callback':
        await case.session.callback('Alex Morgan', 'alex@example.com', 'a website')
    stream = await begin(case)
    stream.latest_text = 'Yes.'
    await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert len(case.decisions.turn_calls) == 1 and events(case, 'turn.decision.reused')
    assert case.conversation.inputs == ['Yes.'] and not events(case, 'speech.backchannel')
    assert all(not value['callback_confirmation_authorized'] for value in case.conversation.contexts)
    assert not [e for e in events(case, 'tool.finished') if e['data'].get('name') == 'create_callback_request' and e['data'].get('status') == 'succeeded']


@pytest.mark.asyncio
async def test_new_pending_callback_invalidates_an_earlier_acknowledgment_context(context_capture):
    case = context_capture
    speaking_reply(case)
    stream = await begin(case)
    stream.latest_text = 'Yes.'
    await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    await case.session.callback('Alex Morgan', 'alex@example.com', 'a website')
    assert not case.session.pending_callback['readback_complete']
    await stop_vad(case)
    await asyncio.wait_for(stream.closed.wait(), 2)
    assert not events(case, 'speech.backchannel')
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert case.conversation.inputs == ['Yes.']
    assert all(not value['callback_confirmation_authorized'] for value in case.conversation.contexts)


@pytest.mark.asyncio
async def test_resumed_voiced_audio_invalidates_preview_without_aborting_its_connection(context_capture):
    case = context_capture
    case.endpoint.release.clear()
    stream = await begin(case)
    stream.latest_text = 'Could you explain'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await asyncio.wait_for(case.endpoint.called.wait(), 1)
    task = case.pipeline.bridge.capture_turn.endpoint_preview
    voiced = (1000).to_bytes(2, 'little', signed=True) * 320
    await case.pipeline.bridge.process_frame(InputAudioRawFrame(voiced, 16000, 1), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0)
    assert not task.done() and not task.cancelling()
    case.endpoint.release.set()
    await asyncio.wait_for(task, 1)
    assert not stream.finishing.is_set() and not case.conversation.inputs


@pytest.mark.asyncio
async def test_one_speculative_request_per_quiet_gap_coalesces_asr_updates(context_capture):
    case = context_capture
    stream = await begin(case)
    stream.latest_text = 'What are your opening'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await wait_until(lambda: bool(events(case, 'turn.decision')))
    stream.latest_text = 'What are your opening hours?'
    for _ in range(9):
        await case.pipeline.feed(frame())
    assert len(case.endpoint.inputs) == 1
    await stop_vad(case)
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert len(case.endpoint.inputs) == 2


@pytest.mark.asyncio
async def test_changed_inflight_preview_rechecks_only_the_newest_transcript_once(context_capture):
    case = context_capture
    case.endpoint.release.clear()
    stream = await begin(case)
    stream.latest_text = 'What are your opening'
    for _ in range(9):
        await case.pipeline.feed(frame())
    await asyncio.wait_for(case.endpoint.called.wait(), 1)
    await stop_vad(case)
    await asyncio.sleep(0)
    stream.latest_text = 'What are your opening hours?'
    case.endpoint.release.set()
    await asyncio.wait_for(case.conversation.called.wait(), 2)
    assert [call['text'] for call in case.endpoint.inputs] == [
        'What are your opening', 'What are your opening hours?']
