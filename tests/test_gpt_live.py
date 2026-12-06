"""Live contracts with labeled fake HTTP/WebSocket providers, never voice acceptance."""
import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from voice_agent.config import Settings
from voice_agent.gpt_live import LiveConnection, LiveGateway, LiveProviderError


@pytest.mark.asyncio
async def test_selected_voice_provider_is_session_scoped_and_exported_without_secrets():
    from test_response_filler import FakeConversation, FakeDecisions, FakeSpeech
    from voice_agent.engine import SessionManager
    from voice_agent.store import Store
    settings = Settings(_env_file=None, mode='live', voice_provider='pipeline', response_acknowledgments_enabled=False)
    store = Store(':memory:')
    manager = SessionManager(settings, store, FakeSpeech(), FakeDecisions(), FakeConversation())
    try:
        session = await manager.create(voice_provider='gpt_live', voice_model='gpt-live-1.1')
        assert session.voice_provider == 'gpt_live'
        assert settings.voice_provider == 'pipeline'
        exported = store.export_session(session.id)['session']['config']
        assert exported['voice_provider'] == 'gpt_live' and exported['live_model'] == 'gpt-live-1.1'
        assert 'openai_api_key' not in exported
        assert manager.filler.ack_task is None
    finally:
        await manager.close()
        store.close()


@pytest.mark.asyncio
async def test_webrtc_creation_uses_server_credentials_client_delegation_and_restricted_frontend():
    settings = Settings(_env_file=None, openai_api_key='private-test-key')
    async def handle(request):
        assert str(request.url) == 'https://api.openai.com/v1/live/sessions'
        assert request.headers['authorization'] == 'Bearer private-test-key'
        body = json.loads(request.content)
        assert body['transport'] == {'type': 'webrtc', 'sdp': 'v=0\r\ntest-offer'}
        assert body['session']['model'] == 'gpt-live-1.1'
        assert body['session']['delegation'] == {'type': 'client'}
        assert body['session']['client']['data_channel']['allowed_client_events'] == []
        assert body['session']['store'] is False
        return httpx.Response(201, json={'session': {'id': 'live_opaque'}, 'transport': {'type': 'webrtc', 'sdp': 'v=0\r\nanswer'}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await LiveGateway(settings, client=client).create('v=0\r\ntest-offer', 'gpt-live-1.1')
    assert result == {'session_id': 'live_opaque', 'sdp': 'v=0\r\nanswer'}
    assert 'private-test-key' not in json.dumps(result)


@pytest.mark.asyncio
async def test_live_rejects_missing_key_and_invalid_model_without_provider_call():
    async def handle(request):
        pytest.fail('Invalid local configuration must not start a paid session')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        gateway = LiveGateway(Settings(_env_file=None, openai_api_key=''), client=client)
        with pytest.raises(LiveProviderError):
            await gateway.create('v=0\r\noffer', 'gpt-live-1.1')
        gateway = LiveGateway(Settings(_env_file=None, openai_api_key='test'), client=client)
        with pytest.raises(ValueError):
            await gateway.create('v=0\r\noffer', 'arbitrary-unapproved-model')


@pytest.mark.asyncio
async def test_provider_errors_are_redacted_and_not_retried():
    calls = []
    async def handle(request):
        calls.append(request)
        return httpx.Response(403, json={'error': {'message': 'sensitive provider detail'}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(LiveProviderError) as error:
            await LiveGateway(Settings(_env_file=None, openai_api_key='test'), client=client).create('v=0\r\noffer', 'gpt-live-1.1')
    assert len(calls) == 1
    assert 'sensitive' not in str(error.value)


@pytest.mark.asyncio
async def test_live_captions_and_replayed_delegations_never_claim_playback_or_duplicate_work():
    events, requests = [], []
    async def start_turn(**kwargs):
        requests.append(kwargs)
    session = SimpleNamespace(ended=False, paused=False, settings=Settings(_env_file=None),
        metrics={}, emit=lambda kind, data: events.append((kind, data)), start_turn=start_turn)
    live = LiveConnection(session, 'live_test')
    await live.handle({'type': 'session.input_transcript.delta', 'event_id': 'input1', 'delta': 'What are your hours?', 'start_ms': 100, 'end_ms': 1000})
    await live.handle({'type': 'session.output_transcript.delta', 'event_id': 'output1', 'delta': 'Please confirm your callback.', 'start_ms': 1100, 'end_ms': 1800})
    delegation = {'type': 'session.delegation.created', 'event_id': 'delegation1', 'delegation': {'id': 'opaque_delegation', 'target': 'client'}}
    await live.handle(delegation)
    await live.handle(delegation)
    await live.handle({**delegation, 'event_id': 'replay_with_same_delegation'})
    await asyncio.gather(*live.tasks)
    assert requests == [{'text': 'What are your hours?'}]
    assert all(kind != 'playback.progress' for kind, _ in events)
    assert all(data['playback_verified'] is False for kind, data in events if kind == 'live.caption')


@pytest.mark.asyncio
async def test_native_backend_results_are_not_locally_synthesized_or_treated_as_heard():
    from test_response_filler import FakeDecisions, FakeSpeech
    from voice_agent.engine import SessionManager
    from voice_agent.store import Store
    class Backend:
        async def run_conversation(self, *args):
            yield 'Verified business result.'
    class LiveProbe:
        active_delegation = 'native_task'
        def __init__(self):
            self.results = []
            self.started = time.monotonic()
        async def result(self, *args):
            self.results.append(args)
        async def close(self):
            pass
    store = Store(':memory:')
    speech = FakeSpeech()
    manager = SessionManager(Settings(_env_file=None, mode='live', speech_provider='qwen'), store, speech, FakeDecisions(), Backend())
    try:
        session = await manager.create(voice_provider='gpt_live')
        session.live_connection = LiveProbe()
        await session.start_turn(text='What are your hours?')
        await session.turn_task
        assert session.live_connection.results[0][:2] == ('Verified business result.', 'native_task')
        assert not speech.calls and not session.phrases
        assert not session.context('next')['heard_history']
    finally:
        await manager.close()
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('language', ['en', 'fa'])
async def test_live_callback_stays_unconfirmed_until_exact_pcm_readback_is_rendered(language):
    from test_response_filler import FakeDecisions, FakeSpeech
    from voice_agent.engine import SessionManager
    from voice_agent.store import Store
    class Backend:
        async def run_conversation(self, text, context, deps, cancellation, usage):
            result = await deps.callback('Alex Morgan', 'alex@example.com', 'a website')
            deps.confirmation_text = result['confirmation_text']
            yield deps.confirmation_text
    class LiveProbe:
        active_delegation = 'callback_task'
        def __init__(self):
            self.started = time.monotonic()
            self.blocked = False
        async def block_for_readback(self):
            self.blocked = True  # Explicit fake of the browser output-mute acknowledgment.
        async def close(self):
            pass
    store = Store(':memory:')
    manager = SessionManager(Settings(_env_file=None, mode='live', speech_provider='qwen', language=language), store, FakeSpeech(), FakeDecisions(), Backend())
    try:
        session = await manager.create(voice_provider='gpt_live')
        session.live_connection = LiveProbe()
        await session.start_turn(text='Please arrange a callback.')
        await session.turn_task
        await asyncio.sleep(0)
        phrase = next(iter(session.phrases.values()))
        assert session.live_connection.blocked and phrase.text == session.pending_callback['readback']
        if language == 'fa':
            assert phrase.text.startswith('لطفاً تأیید')
        assert not session.pending_callback['readback_complete']
        assert not session.context('بله' if language == 'fa' else 'Yes')['callback_confirmation_authorized']
        native = LiveConnection(session, 'live_test')
        await native.handle({'type': 'session.output_transcript.delta', 'event_id': 'caption_only',
            'delta': phrase.text, 'start_ms': 100, 'end_ms': 5000})
        assert not session.pending_callback['readback_complete'], 'Caption wording cannot authorize a callback'
        phrase.sent_samples = phrase.total_samples
        await session.playback_progress({'generation_id': session.generation, 'phrase_id': phrase.phrase_id,
            'samples_played': phrase.total_samples, 'completed': True})
        assert session.pending_callback['readback_complete']
        assert session.context('بله' if language == 'fa' else 'Yes')['callback_confirmation_authorized']
    finally:
        await manager.close()
        store.close()


@pytest.mark.asyncio
async def test_live_voice_cost_survives_transport_teardown():
    from test_response_filler import FakeConversation, FakeDecisions, FakeSpeech
    from voice_agent.engine import SessionManager
    from voice_agent.store import Store
    store = Store(':memory:')
    manager = SessionManager(Settings(_env_file=None, mode='live'), store, FakeSpeech(), FakeDecisions(), FakeConversation())
    try:
        session = await manager.create(voice_provider='gpt_live')
        session.metrics['live_voice_seconds'] = 60
        session.live_connection = SimpleNamespace(started=time.monotonic())
        session.update_cost()
        session.live_connection = None
        session.update_cost()
        assert session.metrics['live_voice_cost_usd'] == .05
        assert session.metrics['total_cost_usd'] >= .05
    finally:
        await manager.close()
        store.close()
