"""Panel configuration contracts; provider calls use explicitly labeled fakes."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from voice_agent.agent_configuration import AgentConfiguration
from voice_agent.config import Settings
from voice_agent.engine import SessionManager
from voice_agent.gpt_live import LiveGateway
from voice_agent.main import create_app
from voice_agent.store import Store
from test_response_filler import FakeDecisions, FakeSpeech


def configured_manager(path=':memory:'):
    settings = Settings(_env_file=None, language='fa', operator_token='test-panel-operator')
    store = Store(path)
    return settings, SessionManager(settings, store, FakeSpeech(), FakeDecisions())


def panel_configuration(**changes):
    return AgentConfiguration(business_name='Cedar Test Business',
        documents=[{'title':'Services.md', 'text':'We repair bicycles. An initial safety check costs 12 euros.'}],
        system_prompt='Use short, friendly replies. Call yourself Cedar.', **changes)


def test_configuration_api_auth_validation_conflicts_and_no_sample_fact_mixing():
    settings, manager = configured_manager()
    with TestClient(create_app(settings, manager=manager)) as client:
        assert client.get('/configuration').status_code == 401
        assert client.post('/configuration', json=panel_configuration().model_dump()).status_code == 401
        headers = {'Authorization': 'Bearer test-panel-operator', 'Origin':'http://localhost:8000'}
        original = client.get('/configuration', headers=headers)
        assert original.headers['cache-control'] == 'no-store'
        assert original.json()['source']['sample_data'] is True
        data = panel_configuration(language='en').model_dump()
        assert client.post('/configuration', json=data, headers={**headers, 'Origin':'https://evil.example'}).status_code == 403
        result = client.post('/configuration', json=data, headers=headers)
        assert result.status_code == 200 and result.json()['configuration']['revision'] == 1
        assert result.json()['source']['sample_data'] is False
        assert manager.settings.language == 'en'
        assert manager.settings.qwen_tts_voice == 'Emily_v3.1'
        info = manager.business.get_business_info('overview')['information']
        assert info['name'] == 'Cedar Test Business' and 'bicycles' in info['documents'][0]['text']
        assert 'pricing' not in info and 'Northstar' not in json.dumps(info)
        assert client.post('/configuration', json=data, headers=headers).status_code == 409
        current = result.json()['configuration']
        for invalid in ({**current, 'language':'zz'}, {**current, 'system_prompt':' '},
                        {**current, 'documents':[{'title':'x', 'text':'x'*10001}]},
                        {**current, 'documents':[{'title':'x', 'text':'a'*6000}]*2},
                        {**current, 'documents':[{'title':'x', 'text':'\u0000binary'}]}):
            assert client.post('/configuration', json=invalid, headers=headers).status_code == 422
        assert client.get('/configuration', headers=headers).json()['configuration'] == current
        session = client.post('/sessions', json={'mode':'demo'}, headers=headers).json()
        assert session['config']['configuration_revision'] == 1
        assert session['config']['business_document_titles'] == ['Services.md']
        blocked = client.post('/configuration', json={**current, 'language':'fa'}, headers=headers)
        assert blocked.status_code == 409 and manager.settings.language == 'en'


@pytest.mark.asyncio
async def test_saved_settings_survive_restart_and_removing_docs_restores_file(tmp_path):
    path = tmp_path / 'panel.sqlite3'
    settings, manager = configured_manager(path)
    manager.conversation._agent = object()  # A cached fake agent must be invalidated after prompt changes.
    saved = await manager.update_configuration(panel_configuration())
    assert manager.conversation._agent is None
    await manager.close(); manager.store.close()
    settings, manager = configured_manager(path)
    try:
        assert manager.agent_configuration.model_dump() == saved['configuration']
        assert settings.system_prompt == panel_configuration().system_prompt
        assert manager.business.info['documents'][0]['title'] == 'Services.md'
        config = manager.agent_configuration.model_copy(update={'documents':[]})
        await manager.update_configuration(config)
        assert manager.business.info['sample_data'] is True
        assert manager.business.info['name'] == 'Northstar Studio'
    finally:
        await manager.close(); manager.store.close()


@pytest.mark.asyncio
async def test_saved_prompt_and_language_reach_both_model_instructions():
    settings, manager = configured_manager()
    try:
        await manager.update_configuration(panel_configuration())
        settings.openai_api_key = 'fake-network-key'
        async def handler(request):
            instructions = json.loads(request.content)['session']['instructions']
            assert 'Call yourself Cedar.' in instructions and 'Persian' in instructions
            assert 'callback confirmation' in instructions
            return httpx.Response(201, json={'session':{'id':'fake-session'}, 'transport':{'sdp':'v=0\r\nanswer'}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await LiveGateway(settings, client=client).create('v=0\r\noffer', 'gpt-live-1.1')
        # Replace only the model, retaining the actual application's prompt construction.
        from pydantic_ai.models.test import TestModel
        manager.conversation.model = TestModel()
        instructions = manager.conversation.agent()._instructions
        assert any('Call yourself Cedar.' in part.instruction and 'Persian' in part.instruction for part in instructions)
    finally:
        await manager.close(); manager.store.close()


@pytest.mark.asyncio
async def test_live_delegation_reads_panel_documents_before_backend_execution():
    settings, manager = configured_manager()
    settings.mode = 'live'
    class Backend:
        async def run_conversation(self, text, context, *args):
            approved = context['approved_business_information']
            assert approved['sample_data'] is False
            assert approved['information']['documents'][0]['text'] == panel_configuration().documents[0].text
            assert 'services' not in approved['information']
            yield 'بررسی اولیه دوازده یورو هزینه دارد.'
    class LiveProbe:
        active_delegation = 'fake-delegation'
        started = time.monotonic()
        results = []
        async def result(self, text, *args):
            self.results.append(text)
        async def close(self):
            pass
    try:
        await manager.update_configuration(panel_configuration())
        manager.conversation = Backend()
        session = await manager.create(voice_provider='gpt_live')
        probe = session.live_connection = LiveProbe()
        await session.start_turn(text='هزینه بررسی اولیه چقدر است؟')
        await session.turn_task
        assert probe.results == ['بررسی اولیه دوازده یورو هزینه دارد.']
        assert not session.context('دوباره بگویید')['completed_tool_facts'], 'Do not repeat full document snapshots in turn history'
    finally:
        await manager.close(); manager.store.close()
