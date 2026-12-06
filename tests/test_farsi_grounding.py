"""Farsi and document grounding regressions; network/model responses are labeled fakes."""
import json
import time

import httpx
import pytest

from voice_agent.business import BusinessTools
from voice_agent.config import ROOT, Settings
from voice_agent.gpt_live import LiveGateway
from voice_agent.store import Store


def test_approved_overview_and_persian_topic_names_return_actual_source_facts():
    store = Store(':memory:')
    try:
        business = BusinessTools(store, ROOT / 'data/business.json')
        overview = business.get_business_info('overview')
        assert overview['known'] is True and overview['sample_data'] is True
        assert overview['information']['name'] == business.info['name']
        assert overview['information']['pricing'] == business.info['pricing']
        assert business.get_business_info('خدمات')['information'] == business.info['services']
        assert business.get_business_info('ساعات کاری')['information'] == business.info['hours']
        assert not business.get_business_info('سیاست بیمه')['known']
    finally:
        store.close()


@pytest.mark.asyncio
async def test_live_language_and_business_identity_are_seeded_at_creation():
    async def handle(request):
        body = json.loads(request.content)
        prompt = body['session']['instructions']
        assert 'فارسی' in prompt and 'English voice assistant' not in prompt
        assert 'Persian' in prompt and 'backend' in prompt
        identity = body['session']['input'][0]['content'][0]['text']
        assert 'Test Studio' in identity and 'services' in identity and 'sample_data' in identity
        return httpx.Response(201, json={'session': {'id': 'live_fake'}, 'transport': {'sdp': 'v=0\r\nanswer'}})
    settings = Settings(_env_file=None, language='fa', openai_api_key='fake-test-key')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await LiveGateway(settings, client=client).create('v=0\r\noffer', 'gpt-live-1.1',
            business_context={'business': 'Test Studio', 'sample_data': True, 'available_topics': ['services', 'pricing']})


@pytest.mark.asyncio
async def test_live_backend_gets_approved_facts_even_if_model_never_calls_a_lookup():
    from test_response_filler import FakeDecisions, FakeSpeech
    from voice_agent.engine import SessionManager
    class Backend:
        async def run_conversation(self, text, context, *args):
            approved = context['approved_business_information']
            assert approved['information']['services']
            assert approved['sample_data'] is True
            captions = context['unverified_live_captions']
            assert captions[0]['text'] == 'سؤال قبلی کامل'
            assert context['language'] == 'fa'
            yield 'خدمات شامل طراحی وب‌سایت است.'
    class LiveProbe:
        active_delegation = 'fake_delegation'
        def __init__(self):
            self.started = time.monotonic()
            self.results = []
        async def result(self, *args):
            self.results.append(args)
        async def close(self):
            pass
    store = Store(':memory:')
    manager = SessionManager(Settings(_env_file=None, mode='live', language='fa'), store, FakeSpeech(), FakeDecisions(), Backend())
    try:
        session = await manager.create(voice_provider='gpt_live')
        session.live_connection = LiveProbe()
        for delta in ['سؤال ', 'قبلی ', 'کامل']:
            session.emit('live.caption', {'caption_id':'old-user', 'role':'user', 'delta':delta})
        for _ in range(25):
            session.emit('live.caption', {'caption_id':'later-assistant', 'role':'assistant', 'delta':'کلمه '})
        await session.start_turn(text='درباره خدماتتان توضیح بدهید')
        await session.turn_task
        assert session.live_connection.results, 'A grounded backend result must reach Live'
        lookups = [e for e in store.events_since(session.id) if e['event_type']=='tool.finished']
        assert any(e['data']['result']['topic']=='overview' for e in lookups)
    finally:
        await manager.close()
        store.close()
