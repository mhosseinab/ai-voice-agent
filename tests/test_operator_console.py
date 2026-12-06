"""Operator console contracts: draft/live versions, conversation review, usage and uploads.

Uses the deterministic sample driver and labeled fakes only. Nothing here proves
live speech, provider access or acoustic latency.
"""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from voice_agent.agent_configuration import AgentConfiguration, reply_timing_seconds
from voice_agent.config import Settings
from voice_agent.documents import DocumentError, extract_text
from voice_agent.engine import BusyError, SessionManager
from voice_agent.main import create_app
from voice_agent.store import Store
from test_response_filler import FakeDecisions, FakeSpeech

HEADERS = {'Authorization': 'Bearer console-operator', 'Origin': 'http://localhost:8000'}


def manager_for(path=':memory:'):
    settings = Settings(_env_file=None, language='en', operator_token='console-operator')
    return settings, SessionManager(settings, Store(path), FakeSpeech(), FakeDecisions())


def edited(manager, **changes):
    base = manager.agent_configuration.model_dump()
    return AgentConfiguration.model_validate({**base, **changes})


@pytest.mark.asyncio
async def test_draft_is_invisible_to_callers_until_published_and_previous_version_can_return():
    settings, manager = manager_for()
    try:
        assert manager.agent_configuration.revision == 0
        draft = edited(manager, business_name='Cedar Bikes', opening_hours='Mon–Fri 9–17', manner='brief',
                       reply_timing='patient', voice='cedar',
                       documents=[{'title': 'Prices', 'text': 'A safety check costs 12 euros.'}])
        view = await manager.save_draft(draft)
        assert view['draft']['business_name'] == 'Cedar Bikes'
        assert view['draft']['documents'][0]['updated_at']
        # Callers still get the live (sample) version.
        assert manager.business.info['sample_data'] is True
        assert settings.live_voice == 'marin' and settings.vad_stop_seconds == 0.6

        # A draft test applies the draft to that session only.
        session = await manager.create(mode='demo', variant='draft')
        store_config = manager.store.get_session(session.id)['config']
        assert store_config['configuration_variant'] == 'draft'
        assert store_config['live_voice'] == 'cedar' and store_config['vad_stop_seconds'] == 0.9
        assert manager.business.info['name'] == 'Cedar Bikes' and manager.business.info['hours'] == 'Mon–Fri 9–17'
        assert 'one short sentence' in settings.system_prompt
        with pytest.raises(BusyError):
            await manager.publish(0)
        await session.stop()
        assert manager.business.info['sample_data'] is True and settings.live_voice == 'marin'

        # Phone and default sessions never use the draft.
        session = await manager.create(mode='demo')
        assert manager.store.get_session(session.id)['config']['configuration_variant'] == 'live'
        await session.stop()

        published = await manager.publish(0)
        assert published['draft'] is None and published['configuration']['revision'] == 1
        assert manager.business.info['name'] == 'Cedar Bikes' and settings.vad_stop_seconds == 0.9
        with pytest.raises(ValueError):
            await manager.publish(1)  # nothing left to publish

        await manager.save_draft(edited(manager, business_name='Cedar Bikes & Repairs'))
        restored = await manager.restore_previous(1)
        assert restored['configuration']['revision'] == 2
        assert restored['configuration']['business_name'] == 'Your business'
        assert manager.business.info['sample_data'] is True
        # The working draft survives and is rebased on the restored version.
        assert restored['draft']['business_name'] == 'Cedar Bikes & Repairs'
        with pytest.raises(ValueError):
            await manager.save_draft(edited(manager, revision=0, business_name='stale'))
    finally:
        await manager.close(); manager.store.close()


@pytest.mark.asyncio
async def test_saving_a_draft_equal_to_live_clears_it_and_draft_test_requires_changes():
    settings, manager = manager_for()
    try:
        await manager.save_draft(edited(manager, manner='detailed'))
        view = await manager.save_draft(edited(manager))
        assert view['draft'] is None
        with pytest.raises(ValueError):
            await manager.create(mode='demo', variant='draft')
    finally:
        await manager.close(); manager.store.close()


def test_reply_timing_is_bounded_relative_to_the_server_default():
    assert reply_timing_seconds('balanced', 0.6) == 0.6
    assert reply_timing_seconds('quick', 0.3) == 0.2
    assert reply_timing_seconds('patient', 1.9) == 2.0
    with pytest.raises(ValueError):
        AgentConfiguration(voice='not-a-voice')


@pytest.mark.asyncio
async def test_unanswered_question_is_flagged_and_can_be_marked_resolved():
    settings, manager = manager_for()
    try:
        session = await manager.create(mode='demo')
        await session.start_turn(text='Do you sell gift cards?')
        await session.turn_task
        await session.stop()
        answered = await manager.create(mode='demo')
        await answered.start_turn(text='What are your opening hours?')
        await answered.turn_task
        await answered.stop()
        empty = await manager.create(mode='demo')
        await empty.stop()

        data = manager.conversations()
        calls = {c['session_id']: c for c in data['conversations']}
        assert calls[session.id]['outcome'] == 'unanswered' and calls[session.id]['needs_review']
        assert calls[session.id]['first_question'] == 'Do you sell gift cards?'
        assert calls[answered.id]['outcome'] == 'answered' and not calls[answered.id]['needs_review']
        assert calls[empty.id]['outcome'] == 'empty' and not calls[empty.id]['needs_review']
        assert data['counts']['needs_review'] == 1
        assert data['unanswered_questions'][0]['question'] == 'Do you sell gift cards?'

        manager.store.set_review(session.id, True)
        data = manager.conversations()
        assert data['counts']['needs_review'] == 0 and not data['unanswered_questions']
    finally:
        await manager.close(); manager.store.close()


def test_console_api_requires_operator_and_round_trips():
    settings, manager = manager_for()
    with TestClient(create_app(settings, manager=manager)) as client:
        for path in ('/conversations', '/usage'):
            assert client.get(path).status_code == 401
        assert client.post('/configuration/publish', json={'revision': 0}).status_code == 401
        assert client.get('/auth/status').json() == {'authenticated': False}
        assert client.get('/auth/status', headers=HEADERS).json() == {'authenticated': True}

        view = client.get('/configuration', headers=HEADERS).json()
        assert view['draft'] is None and 'cedar' in view['voices']
        draft = {**view['configuration'], 'business_name': 'Cedar Bikes', 'opening_hours': 'Daily 8–18'}
        saved = client.post('/configuration/draft', json=draft, headers=HEADERS)
        assert saved.status_code == 200 and saved.json()['draft']['opening_hours'] == 'Daily 8–18'
        assert client.post('/configuration/draft', json={**draft, 'manner': 'loud'}, headers=HEADERS).status_code == 422

        session = client.post('/sessions', json={'mode': 'demo', 'configuration': 'draft'}, headers=HEADERS).json()
        assert session['config']['configuration_variant'] == 'draft'
        assert client.post('/configuration/publish', json={'revision': 0}, headers=HEADERS).status_code == 409
        client.post(f"/sessions/{session['session_id']}/stop", headers=HEADERS)

        assert client.post('/configuration/publish', json={'revision': 5}, headers=HEADERS).status_code == 409
        live = client.post('/configuration/publish', json={'revision': 0}, headers=HEADERS).json()
        assert live['configuration']['business_name'] == 'Cedar Bikes' and live['history'][0]['revision'] == 1
        assert client.post('/configuration/draft/discard', headers=HEADERS).json()['draft'] is None

        usage = client.get('/usage', headers=HEADERS).json()
        assert usage['project_budget_usd'] == settings.max_project_cost_usd and usage['month_cost_usd'] == 0
        listed = client.get('/conversations', headers=HEADERS).json()
        assert listed['counts']['all'] == 1
        sid = listed['conversations'][0]['session_id']
        assert client.post(f'/conversations/{sid}/review', json={'resolved': True}, headers=HEADERS).json() == {'resolved': True}
        assert client.post('/conversations/missing/review', json={'resolved': True}, headers=HEADERS).status_code == 404

        upload = client.post('/knowledge/extract', content='Prices\nA check costs 12 euros.'.encode(),
                             headers={**HEADERS, 'X-Filename': 'Price%20list.txt'})
        assert upload.status_code == 200 and upload.json() == {'title': 'Price list', 'text': 'Prices\nA check costs 12 euros.'}
        bad = client.post('/knowledge/extract', content=b'MZ\x00\x01', headers={**HEADERS, 'X-Filename': 'tool.exe'})
        assert bad.status_code == 422
        big = client.post('/knowledge/extract', content=b'a' * (5 * 1024 * 1024 + 2048), headers={**HEADERS, 'X-Filename': 'a.txt'})
        assert big.status_code == 413


def _docx(paragraphs):
    ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('word/document.xml', f'<?xml version="1.0"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


def _pdf(text):
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>']
    stream = f'BT /F1 12 Tf 20 100 Td ({text}) Tj ET'.encode()
    objects.append(b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    out, offsets = bytearray(b'%PDF-1.4\n'), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets)
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(out)


def test_word_pdf_and_text_extraction_and_clear_errors():
    assert extract_text('Opening hours.docx', _docx(['Monday 9-17', 'Closed Sunday'])) == {
        'title': 'Opening hours', 'text': 'Monday 9-17\nClosed Sunday'}
    assert 'Safety check 12 EUR' in extract_text('prices.pdf', _pdf('Safety check 12 EUR'))['text']
    assert extract_text('faq.md', '﻿# FAQ\r\n\r\n\r\n\r\nYes'.encode())['text'] == '# FAQ\n\nYes'
    for name, data, message in (('old.doc', b'x', 'Word (.docx)'), ('broken.docx', b'not a zip', '.docx'),
                                ('latin.txt', 'café'.encode('latin-1'), 'UTF-8'), ('empty.txt', b'', 'empty'),
                                ('blank.txt', b'   \n', 'No readable text'), ('broken.pdf', b'%PDF-1.4 junk', 'PDF')):
        with pytest.raises(DocumentError, match=message.replace('(', r'\(').replace(')', r'\)').replace('.', r'\.')):
            extract_text(name, data)


@pytest.mark.asyncio
async def test_taught_answer_is_found_only_by_exact_question():
    settings, manager = manager_for()
    try:
        await manager.update_configuration(edited(manager, documents=[{'title': 'Answers to caller questions',
            'text': 'Q: Do you sell gift cards?\nA: Yes, from 50 euros.\n\nQ: Open on Sundays?\nA: No.'}]))
        tools = manager.business
        assert tools.get_business_info('do you sell gift cards')['information'] == 'Yes, from 50 euros.'
        assert tools.get_business_info('Open on Sundays?')['information'] == 'No.'
        assert tools.get_business_info('gift cards')['known'] is False
        session = await manager.create(mode='demo')
        await session.start_turn(text='Do you sell gift cards?')
        await session.turn_task
        await session.stop()
        call = manager.conversations()['conversations'][0]
        assert call['outcome'] == 'answered' and not call['needs_review']
    finally:
        await manager.close(); manager.store.close()


@pytest.mark.asyncio
async def test_voice_lab_language_choice_applies_to_one_test_only():
    settings, manager = manager_for()
    try:
        assert manager.agent_configuration.language == 'en'
        session = await manager.create(mode='demo', language='fa')
        config = manager.store.get_session(session.id)['config']
        assert config['language'] == 'fa' and config['language_override'] == 'fa'
        assert settings.language == 'fa'
        await session.stop()
        assert settings.language == 'en' and manager.agent_configuration.language == 'en'
        same = await manager.create(mode='demo', language='en')
        assert manager.store.get_session(same.id)['config']['language_override'] is None
        await same.stop()
    finally:
        await manager.close(); manager.store.close()


def test_engine_languages_and_qwen_farsi_is_refused():
    settings = Settings(_env_file=None, mode='live', language='fa', speech_provider='qwen', operator_token='console-operator',
                        qwen_speech_api_key='placeholder', qwen_speech_workspace_id='ws-placeholder')
    class ConfiguredSpeech(FakeSpeech):  # labeled fake: configuration readiness only, no provider call
        async def health(self):
            return {'ready': True, 'output_sample_rate': 24000, 'provider': 'qwen'}
    manager = SessionManager(settings, Store(':memory:'), ConfiguredSpeech(), FakeDecisions())
    with TestClient(create_app(settings, manager=manager)) as client:
        profiles = {p['id']: p for p in client.get('/health/ready').json()['voice_profiles']}
        assert profiles['gpt_live']['languages'] == ['fa', 'en'] and profiles['pipeline']['languages'] == ['en']
        # With Farsi saved, Qwen readiness is still judged for the English test it can run.
        assert 'Use GPT-Live for Farsi' not in profiles['pipeline']['reason']
        refused = client.post('/sessions', json={'mode': 'live', 'voice_provider': 'pipeline', 'language': 'fa'}, headers=HEADERS)
        assert refused.status_code == 409 and 'GPT-Live' in refused.json()['detail']
        assert client.post('/sessions', json={'language': 'de'}, headers=HEADERS).status_code == 422
