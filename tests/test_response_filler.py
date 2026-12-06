"""Offline filler scheduling/ack tests with labeled speech and conversation fakes."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio

from voice_agent.config import Settings
from voice_agent.engine import SessionManager
from voice_agent.speech import Waveform
from voice_agent.store import Store


class FakeSpeech:
    def __init__(self):
        self.calls = []
        self.warm_release = asyncio.Event()
        self.warm_release.set()

    async def synthesize(self, text, job):
        self.calls.append((text, job))
        await self.warm_release.wait()
        return Waveform(bytes(2880), 24000, 1)

    async def stream_synthesize(self, text, job):
        yield bytes(1920)

    async def cancel(self, job):
        pass

    async def close(self):
        pass


class FakeConversation:
    def __init__(self):
        self.release = asyncio.Event()

    async def run_conversation(self, *args):
        await self.release.wait()
        yield 'The answer.'


class FakeDecisions:
    async def decide_transcript(self, *args):
        return {'status': 'unavailable', 'evidence': None, 'frustration_score': None,
                'frustration_value': None, 'style': 'neutral_concise', 'playful_allowed': False,
                'source_turn': 1, 'age_ms': 0, 'input_tokens': 0}

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_context_acknowledgments_are_bounded_cached_and_never_warm_stock_hold():
    from voice_agent.filler import FillerCache
    speech = FakeSpeech()
    cache = FillerCache(speech)
    cache.start_acknowledgments()
    await cache.ack_task
    assert set(cache.acknowledgments) == {'clarification', 'detail', 'situation'}
    assert cache.task is None and cache.wave is None
    assert 'One moment.' not in [text for text, _ in speech.calls]
    calls = len(speech.calls)
    cache.start_acknowledgments()
    assert len(speech.calls) == calls
    await cache.close()


@pytest.mark.asyncio
async def test_overlong_acknowledgment_is_not_cached():
    from voice_agent.filler import FillerCache
    speech = FakeSpeech()
    async def synthesize(text, job):
        return Waveform(bytes(84480), 24000, 1)  # 1.76 seconds, too long for a reaction.
    speech.synthesize = synthesize
    cache = FillerCache(speech)
    cache.start_acknowledgments()
    await cache.ack_task
    assert not cache.acknowledgments
    await cache.close()


@pytest_asyncio.fixture
async def filler_session():
    settings = Settings(_env_file=None, mode='live', speech_provider='qwen').model_copy(update={
        'response_filler_enabled': True, 'response_filler_delay_seconds': .01,
        'response_filler_cooldown_seconds': 20,
    })
    store = Store(':memory:')
    speech, conversation = FakeSpeech(), FakeConversation()
    manager = SessionManager(settings, store, speech, FakeDecisions(), conversation)
    session = await manager.create()
    yield SimpleNamespace(manager=manager, session=session, speech=speech, conversation=conversation)
    conversation.release.set()
    speech.warm_release.set()
    await manager.close()
    store.close()


def events(fixture, kind):
    return [e for e in fixture.manager.store.events_since(fixture.session.id) if e['event_type'] == kind]


@pytest.mark.asyncio
async def test_default_slow_reply_allows_silence_without_warming_or_playing_stock_filler(monkeypatch):
    monkeypatch.delenv('VOICE_RESPONSE_FILLER_ENABLED', raising=False)
    settings = Settings(_env_file=None, mode='live', speech_provider='qwen')
    store = Store(':memory:')
    speech, conversation = FakeSpeech(), FakeConversation()
    manager = SessionManager(settings, store, speech, FakeDecisions(), conversation)
    try:
        session = await manager.create()
        assert manager.filler.task is None, 'Default sessions must not synthesize the stock filler'
        await session.start_turn(text='What are your hours?')
        await asyncio.sleep(settings.response_filler_delay_seconds + .05)
        assert session.filler_task is None
        assert not any(e['event_type'] == 'filler.started' for e in store.events_since(session.id))
        conversation.release.set()
        await asyncio.wait_for(session.turn_task, 1)
        assert all(p.kind == 'answer' for p in session.phrases.values())
    finally:
        conversation.release.set()
        speech.warm_release.set()
        await manager.close()
        store.close()


@pytest.mark.asyncio
async def test_slow_turn_filler_is_separate_from_answer_history_confirmation_and_latency(filler_session):
    fixture, session = filler_session, filler_session.session
    await session.start_turn(text='What are your hours?')
    first = await asyncio.wait_for(session.audio_queue.get(), 1)
    assert events(fixture, 'filler.started') and not events(fixture, 'assistant.phrase.ready')
    filler = session.phrases[(session.generation, first.phrase)]
    assert filler.kind == 'filler'
    filler.sent_samples = filler.total_samples
    session.pending_callback = {'generation': session.generation, 'readback': filler.text, 'readback_complete': False, 'name': 'Alex', 'contact': 'alex@example.com', 'reason': 'test'}
    await session.playback_progress({'generation_id': session.generation, 'phrase_id': first.phrase,
                                     'samples_played': filler.total_samples, 'completed': True})
    assert session.metrics.get('filler_first_audio_ms') is not None
    assert 'first_audio_ms' not in session.metrics
    assert not session.pending_callback['readback_complete']
    assert not any(h['role'] == 'assistant' for h in session.context('next')['heard_history'])
    fixture.conversation.release.set()
    await asyncio.wait_for(session.turn_task, 1)
    packets = []
    while not session.audio_queue.empty():
        packets.append(session.audio_queue.get_nowait())
    # All filler packets precede all answer packets, with distinct phrase IDs.
    answer_index = next(i for i, p in enumerate(packets) if p.phrase != first.phrase)
    assert all(p.phrase == first.phrase for p in packets[:answer_index])
    assert all(p.phrase != first.phrase for p in packets[answer_index:])
    answer = next(p for p in session.phrases.values() if p.kind == 'answer')
    answer.sent_samples = answer.total_samples
    await session.playback_progress({'generation_id': session.generation, 'phrase_id': answer.phrase_id,
                                     'samples_played': answer.total_samples, 'completed': True})
    assert session.metrics.get('first_audio_ms') is not None
    assert not session.pending_callback['readback_complete']
    assert [h['text'] for h in session.context('next')['heard_history'] if h['role'] == 'assistant'] == ['The answer.']


@pytest.mark.asyncio
async def test_fast_answer_does_not_queue_filler(filler_session):
    fixture = filler_session
    fixture.conversation.release.set()
    await fixture.session.start_turn(text='Hello')
    await asyncio.wait_for(fixture.session.turn_task, 1)
    await asyncio.sleep(.03)
    assert not events(fixture, 'filler.started')
    assert all(p.kind == 'answer' for p in fixture.session.phrases.values())


@pytest.mark.asyncio
async def test_interrupt_cancels_pending_filler_and_late_warmup_cannot_send_audio(filler_session):
    fixture = filler_session
    fixture.speech.warm_release.clear()
    await fixture.session.start_turn(text='Hello')
    await fixture.session.interrupt('test')
    fixture.speech.warm_release.set()
    await asyncio.sleep(.04)
    assert not events(fixture, 'filler.started')
    assert fixture.session.audio_queue.empty()


@pytest.mark.asyncio
async def test_pending_callback_and_yield_request_never_receive_filler(filler_session):
    fixture = filler_session
    fixture.session.pending_callback = {'generation': 0, 'readback_complete': False, 'name': 'Alex', 'contact': 'alex@example.com', 'reason': 'test'}
    await fixture.session.start_turn(text='Please save my callback')
    await asyncio.sleep(.04)
    assert not events(fixture, 'filler.started')
    fixture.conversation.release.set()
    await asyncio.wait_for(fixture.session.turn_task, 1)
    await fixture.session.start_turn(text='Stop')
    await asyncio.wait_for(fixture.session.turn_task, 1)
    assert not events(fixture, 'filler.started')


@pytest.mark.asyncio
async def test_recent_filler_is_not_repeated_on_the_next_slow_turn(filler_session):
    fixture = filler_session
    await fixture.session.start_turn(text='First question')
    await asyncio.wait_for(fixture.session.audio_queue.get(), 1)
    fixture.conversation.release.set()
    await asyncio.wait_for(fixture.session.turn_task, 1)
    while not fixture.session.audio_queue.empty():
        fixture.session.audio_queue.get_nowait()
    fixture.conversation.release.clear()
    await fixture.session.start_turn(text='Second question')
    await asyncio.sleep(.04)
    assert len(events(fixture, 'filler.started')) == 1


@pytest.mark.asyncio
async def test_started_filler_and_ready_answer_never_interleave_under_queue_backpressure(filler_session):
    fixture, session = filler_session, filler_session.session
    await fixture.manager.filler.task
    fixture.manager.filler.wave = Waveform(bytes(48000), 24000, 1)  # One second, larger than queue.
    await session.start_turn(text='First question')
    first = await asyncio.wait_for(session.audio_queue.get(), 1)
    fixture.conversation.release.set()
    packets = [first]
    while not (packets[-1].phrase != first.phrase and packets[-1].flags & 1):
        packets.append(await asyncio.wait_for(session.audio_queue.get(), 1))
    await asyncio.wait_for(session.turn_task, 1)
    transition = next(i for i, p in enumerate(packets) if p.phrase != first.phrase)
    assert transition == 50 and packets[transition - 1].flags == 1
    assert all(p.phrase == first.phrase for p in packets[:transition])
    assert all(p.phrase != first.phrase for p in packets[transition:])


@pytest.mark.asyncio
async def test_optional_cache_failure_does_not_raise_or_retry_every_turn():
    from voice_agent.filler import FillerCache
    class BrokenSpeech:
        calls = 0
        async def synthesize(self, *args):
            self.calls += 1
            raise RuntimeError('labeled provider failure')
    speech = BrokenSpeech()
    cache = FillerCache(speech)
    cache.start()
    await cache.task
    cache.start()
    assert cache.wave is None and speech.calls == 1
    await cache.close()


@pytest.mark.asyncio
async def test_shutdown_cancels_and_awaits_inflight_filler_warmup():
    from voice_agent.filler import FillerCache
    speech = FakeSpeech()
    speech.warm_release.clear()
    cache = FillerCache(speech)
    cache.start()
    await asyncio.sleep(0)
    await asyncio.wait_for(cache.close(), 1)
    assert cache.task.cancelled() and cache.wave is None


@pytest.mark.asyncio
async def test_interrupt_clears_started_filler_and_rejects_its_late_ack(filler_session):
    fixture, session = filler_session, filler_session.session
    await session.start_turn(text='First question')
    packet = await asyncio.wait_for(session.audio_queue.get(), 1)
    old_generation = session.generation
    phrase = session.phrases[(old_generation, packet.phrase)]
    phrase.sent_samples = phrase.total_samples
    await session.interrupt('caller_speech')
    assert session.audio_queue.empty()
    await session.playback_progress({'generation_id': old_generation, 'phrase_id': packet.phrase,
                                     'samples_played': phrase.total_samples, 'completed': True})
    assert not events(fixture, 'filler.completed')
    assert 'filler_first_audio_ms' not in session.metrics
    assert not any(h['role'] == 'assistant' for h in session.context('next')['heard_history'])
