"""Contextual acknowledgment scheduling with labeled fake decisions and speech."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio

from test_response_filler import FakeDecisions, FakeSpeech
from voice_agent.config import Settings
from voice_agent.engine import SessionManager
from voice_agent.speech import Waveform
from voice_agent.store import Store


class BlockedConversation:
    """Controlled answer preparation; does not model language or provider latency."""

    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def run_conversation(self, *args):
        self.started.set()
        await self.release.wait()
        yield 'The answer.'


@pytest_asyncio.fixture
async def acknowledgment_session():
    settings = Settings(_env_file=None, mode='live', speech_provider='qwen').model_copy(update={
        'response_filler_enabled': False, 'response_acknowledgments_enabled': True,
        'response_acknowledgment_delay_seconds': .02,
        'response_acknowledgment_cooldown_seconds': 45,
    })
    store = Store(':memory:')
    speech, conversation = FakeSpeech(), BlockedConversation()
    manager = SessionManager(settings, store, speech, FakeDecisions(), conversation)
    session = await manager.create()
    manager.filler.acknowledgments = {
        choice: Waveform(bytes(2880), 24000, 1)
        for choice in ('detail', 'clarification', 'situation')
    }
    await session.start_turn(text='To clarify, I need support for an existing website.')
    await asyncio.wait_for(conversation.started.wait(), 1)
    yield SimpleNamespace(manager=manager, session=session, conversation=conversation)
    conversation.release.set()
    speech.warm_release.set()
    await manager.close()
    store.close()


def decision(session, choice='detail', probability=.95):
    """Explicit fake native envelope; no lexical acknowledgment classifier."""
    return {'source_turn': session.turn, 'business_decision': {
        'status': 'available', 'input_kind': 'transcript', 'source_turn': session.turn,
        'human_requested': {'probability_yes': .01},
        'intent': {'choice': 'business_information'},
        'acknowledgment': {'choice': choice, 'confidence': probability,
            'probabilities': {option: probability if option == choice else (1 - probability) / 3
                              for option in ('none', 'detail', 'clarification', 'situation')}}}}


def events(case, kind):
    return [event for event in case.manager.store.events_since(case.session.id)
            if event['event_type'] == kind]


@pytest.mark.asyncio
@pytest.mark.parametrize(('choice', 'text'), [
    ('detail', 'Got it.'), ('clarification', 'Ah, right.'), ('situation', 'I see.'),
])
async def test_native_context_choice_plays_bounded_acknowledgment_without_stock_hold(acknowledgment_session, choice, text):
    case, session = acknowledgment_session, acknowledgment_session.session
    session._maybe_acknowledge(decision(session, choice), session.turn, session.generation)
    assert session.filler_task is not None
    await asyncio.wait_for(session.filler_task, 1)
    started = events(case, 'filler.started')
    assert len(started) == 1 and started[0]['data']['text'] == text
    assert started[0]['data']['purpose'] == 'contextual_acknowledgment'
    assert not events(case, 'assistant.phrase.ready'), 'The answer is still preparing'
    assert all(phrase.kind == 'filler' for phrase in session.phrases.values())


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['none', 'uncertain', 'stale_turn', 'stale_generation',
                                  'callback', 'handoff', 'human_requested', 'answer_ready'])
async def test_ineligible_context_remains_silent(acknowledgment_session, reason):
    case, session = acknowledgment_session, acknowledgment_session.session
    result, turn, generation = decision(session), session.turn, session.generation
    if reason == 'none':
        result = decision(session, 'none')
    elif reason == 'uncertain':
        result = decision(session, probability=.7)
    elif reason == 'stale_turn':
        result['source_turn'] -= 1
        result['business_decision']['source_turn'] -= 1
    elif reason == 'stale_generation':
        generation -= 1
    elif reason == 'callback':
        session.pending_callback = {'readback_complete': False}
    elif reason == 'handoff':
        result['business_decision']['intent']['choice'] = 'human_handoff'
    elif reason == 'human_requested':
        result['business_decision']['human_requested']['probability_yes'] = .9
    elif reason == 'answer_ready':
        session.answer_audio_ready.set()
    session._maybe_acknowledge(result, turn, generation)
    if session.filler_task:
        await asyncio.wait_for(session.filler_task, 1)
    assert not events(case, 'filler.started')
    assert session.audio_queue.empty()


@pytest.mark.asyncio
async def test_ready_answer_cancels_pending_acknowledgment(acknowledgment_session):
    case, session = acknowledgment_session, acknowledgment_session.session
    session._maybe_acknowledge(decision(session), session.turn, session.generation)
    assert session.filler_task is not None
    case.conversation.release.set()
    await asyncio.wait_for(session.turn_task, 1)
    await asyncio.sleep(.03)
    assert not events(case, 'filler.started')
    assert all(phrase.kind == 'answer' for phrase in session.phrases.values())


@pytest.mark.asyncio
async def test_caller_interruption_cancels_pending_acknowledgment(acknowledgment_session):
    case, session = acknowledgment_session, acknowledgment_session.session
    generation = session.generation
    session._maybe_acknowledge(decision(session), session.turn, generation)
    await session.user_speech_started()
    await asyncio.sleep(.04)
    assert session.generation > generation
    assert not events(case, 'filler.started')
    assert session.audio_queue.empty()


@pytest.mark.asyncio
async def test_background_decision_keeps_its_original_generation_after_gate_changes(acknowledgment_session):
    case, session = acknowledgment_session, acknowledgment_session.session
    if session.decision_task:
        await session.decision_task
    result = decision(session)

    class DelayedDecisions:
        """Fake provider completes after the originating generation is obsolete."""

        def __init__(self):
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def decide_transcript(self, *args):
            self.started.set()
            await self.release.wait()
            return result

        async def close(self):
            pass

    provider = DelayedDecisions()
    case.manager.decisions = provider
    session.queue_decision('The caller supplied more requirements.', session.turn)
    await asyncio.wait_for(provider.started.wait(), 1)
    # Isolate the generation gate: retain the turn number and thinking state so
    # other eligibility guards cannot hide using the wrong source generation.
    session.generation += 1
    provider.release.set()
    await asyncio.wait_for(session.decision_task, 1)
    await asyncio.sleep(.03)
    assert events(case, 'decision.updated'), 'The late result can remain observable'
    assert not events(case, 'acknowledgment.selected')
    assert not events(case, 'filler.started')
    assert session.audio_queue.empty()


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['cooldown', 'consecutive_turn', 'repeated_choice'])
async def test_acknowledgments_are_occasional_and_not_repeated(acknowledgment_session, reason):
    case, session = acknowledgment_session, acknowledgment_session.session
    session.last_filler_at = time.monotonic() - (10 if reason == 'cooldown' else 60)
    session.last_ack_turn = session.turn - (1 if reason == 'consecutive_turn' else 3)
    session.last_ack_choice = 'detail' if reason == 'repeated_choice' else 'clarification'
    session._maybe_acknowledge(decision(session), session.turn, session.generation)
    if session.filler_task:
        await asyncio.wait_for(session.filler_task, 1)
    assert not events(case, 'filler.started')


@pytest.mark.asyncio
async def test_rendered_acknowledgment_cannot_confirm_callback_or_enter_answer_history(acknowledgment_session):
    case, session = acknowledgment_session, acknowledgment_session.session
    session._maybe_acknowledge(decision(session), session.turn, session.generation)
    await asyncio.wait_for(session.filler_task, 1)
    phrase = next(phrase for phrase in session.phrases.values() if phrase.kind == 'filler')
    phrase.sent_samples = phrase.total_samples
    session.pending_callback = {'generation': session.generation, 'readback': phrase.text,
        'readback_complete': False, 'name': 'Alex', 'contact': 'alex@example.com', 'reason': 'a website'}
    await session.playback_progress({'generation_id': session.generation, 'phrase_id': phrase.phrase_id,
                                    'samples_played': phrase.total_samples, 'completed': True})
    assert events(case, 'filler.completed')
    assert not session.pending_callback['readback_complete']
    assert not any(item['role'] == 'assistant' for item in session.context('next')['heard_history'])
    assert 'first_audio_ms' not in session.metrics
