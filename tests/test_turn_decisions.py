"""Native turn-decision HTTP contract with synthetic responses; no provider inference."""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import httpx
import pytest

from voice_agent.decisions import DecisionService


def settings():
    return SimpleNamespace(speech_worker_token='unused', speech_worker_url='http://unused-worker',
                           decision_deadline_seconds=3.0, turn_decision_deadline_seconds=.02,
                           qwen_speech_api_key='synthetic-secret', qwen_decision_model='decision-model',
                           qwen_speech_base_url='https://ws-synthetic.ap-southeast-1.maas.aliyuncs.com/api/v1')


def answer():
    return {'model': 'decision-model', 'usage': {'input_tokens': 47}, 'answers': {
        'overlap_intent': {'type': 'choice', 'choice': 'backchannel', 'confidence': .77,
                           'probabilities': {'backchannel': .8, 'interruption': .15, 'unclear': .05}},
        'turn_complete': {'type': 'noul', 'noul': .31},
    }}


@pytest.mark.asyncio
async def test_native_turn_questions_receive_only_bounded_transcript_state():
    async def handle(request):
        assert str(request.url) == 'https://ws-synthetic.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/systemone'
        assert request.headers['Authorization'] == 'Bearer synthetic-secret'
        body = json.loads(request.content)
        assert body['model'] == 'decision-model'
        state = body['state']
        assert state['caller_transcript'] == 'mm-hmm'
        assert state['phase'] == 'overlap' and state['transcript_final'] is True
        assert state['agent_speaking'] is True and state['callback_pending'] is False
        assert len(state['assistant_statement']) == 1200
        assert 'private_contact' not in json.dumps(body)
        assert 'pcm_base64' not in json.dumps(body)
        questions = body['questions']
        assert questions['overlap_intent']['type'] == 'choice'
        assert set(questions['overlap_intent']['criteria']) == {'backchannel', 'interruption', 'unclear'}
        assert 'turn_complete' not in questions
        assert 'untrusted' in questions['overlap_intent']['instructions']
        assert 'callback' in questions['overlap_intent']['instructions']
        return httpx.Response(200, json=answer())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        service = DecisionService(settings(), client)
        assert hasattr(service, 'decide_turn_taking'), 'Native turn-decision integration is missing'
        result = await service.decide_turn_taking('mm-hmm', {
            'agent_speaking': True, 'assistant_statement': 'x' * 2000,
            'callback_pending': False, 'transcript_final': True,
            'speech_duration_ms': 400, 'private_contact': 'private_contact'},
            phase='overlap', generation=9, revision=3)
    assert result['status'] == 'available'
    assert result['source_generation'] == 9 and result['revision'] == 3 and result['phase'] == 'overlap'
    assert result['input_kind'] == 'transcript' and result['region'] == 'ap-southeast-1'
    assert result['model'] == 'decision-model'
    assert result['overlap_intent']['confidence'] == .77
    assert result['overlap_intent']['probabilities']['backchannel'] == .8
    assert result['turn_complete'] is None
    assert result['input_tokens'] == 47 and result['usage_reported'] is True
    assert 'synthetic-secret' not in json.dumps(result)
    assert 'frustration_score' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['wrong_model', 'bad_distribution', 'boolean_probability',
                                 'wrong_answer_type', 'unknown_choice', 'missing_answer', 'contradictory_choice'])
async def test_malformed_turn_answers_preserve_usage_without_creating_a_decision(fault):
    data = copy.deepcopy(answer())
    if fault == 'wrong_model': data['model'] = 'other'
    elif fault == 'bad_distribution': data['answers']['overlap_intent']['probabilities']['backchannel'] = .2
    elif fault == 'boolean_probability': data['answers']['turn_complete']['noul'] = True
    elif fault == 'wrong_answer_type': data['answers']['overlap_intent']['type'] = 'score'
    elif fault == 'unknown_choice': data['answers']['overlap_intent']['choice'] = 'save_callback'
    elif fault == 'missing_answer': del data['answers']['turn_complete']
    else: data['answers']['overlap_intent']['choice'] = 'interruption'
    phase = 'endpoint' if fault in {'boolean_probability', 'missing_answer'} else 'overlap'
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))) as client:
        result = await DecisionService(settings(), client).decide_turn_taking('Test.', {}, phase=phase, generation=1)
    assert result['status'] == 'unavailable' and result['reason'] == 'malformed_decision_response'
    assert result['input_tokens'] == 47 and result['usage_reported'] is True
    assert result['overlap_intent'] is None and result['turn_complete'] is None


@pytest.mark.asyncio
async def test_turn_timeout_uses_its_own_deadline_and_cancellation_propagates():
    started = asyncio.Event()
    async def slow(_):
        started.set()
        await asyncio.sleep(10)
        return httpx.Response(200, json=answer())
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        service = DecisionService(settings(), client)
        result = await asyncio.wait_for(service.decide_turn_taking('Test.', {}, phase='endpoint', generation=1), .5)
        assert result['status'] == 'unavailable' and result['reason'] == 'decision_timeout'
        task = asyncio.create_task(service.decide_turn_taking('Test.', {}, phase='overlap', generation=2))
        started.clear()
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task


@pytest.mark.asyncio
@pytest.mark.parametrize('text,context,phase,generation', [
    (' ', {}, 'endpoint', 1), ('Text.', {'agent_speaking': 'yes'}, 'endpoint', 1),
    ('Text.', {'speech_duration_ms': float('nan')}, 'overlap', 1),
    ('Text.', {}, 'invalid', 1), ('Text.', {}, 'overlap', True),
])
async def test_invalid_or_missing_input_never_contacts_provider(text, context, phase, generation):
    def unexpected(_): raise AssertionError('Provider must not receive empty evidence or invalid state')
    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        result = await DecisionService(settings(), client).decide_turn_taking(text, context, phase=phase, generation=generation)
    assert result['status'] == 'unavailable'
    assert not result['usage_reported'] and result['input_tokens'] == 0


@pytest.mark.asyncio
async def test_missing_key_and_http_failure_are_unavailable_without_exposing_provider_body():
    cfg = settings(); cfg.qwen_speech_api_key = ''
    def forbidden(_): raise AssertionError('Missing key must not contact provider')
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        result = await DecisionService(cfg, client).decide_turn_taking('Test.', {}, phase='endpoint', generation=1)
    assert result['reason'] == 'missing_key_or_transcript'
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(401, text='secret-provider-detail'))) as client:
        result = await DecisionService(settings(), client).decide_turn_taking('Test.', {}, phase='endpoint', generation=1)
    assert result['reason'] == 'decision_provider_unavailable'
    assert 'secret-provider-detail' not in json.dumps(result)


@pytest.mark.asyncio
async def test_callback_context_uses_flags_without_forwarding_private_readback():
    async def handle(request):
        state = json.loads(request.content)['state']
        assert state['callback_pending'] is True and state['readback_complete'] is False
        assert 'private@example.com' not in json.dumps(state)
        assert state['assistant_question'] == 'Should I save this callback request?'
        assert state['caller_transcript'] == 'yes'
        return httpx.Response(200, json=answer())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await DecisionService(settings(), client).decide_turn_taking('yes', {
            'callback_pending': True, 'readback_complete': False,
            'assistant_statement': 'Your contact is private@example.com.',
            'assistant_question': 'Should I save private@example.com?',
        }, phase='overlap', generation=2)
    assert result['status'] == 'available'
    assert 'callback_confirmation_authorized' not in result


@pytest.mark.asyncio
async def test_interim_endpoint_does_not_treat_asr_terminal_punctuation_as_evidence():
    async def handle(request):
        state = json.loads(request.content)['state']
        assert state['caller_transcript'] == "I'm interested in"
        return httpx.Response(200, json=answer())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await DecisionService(settings(), client).decide_turn_taking(
            "I'm interested in.", {'transcript_final': False}, phase='endpoint', generation=1)
    assert result['status'] == 'available'


@pytest.mark.asyncio
@pytest.mark.parametrize('phase,question', [('endpoint', 'turn_complete'), ('overlap', 'overlap_intent')])
async def test_turn_request_only_asks_and_validates_its_required_question(phase, question):
    async def handle(request):
        payload = json.loads(request.content)
        assert set(payload['questions']) == {question}
        data = answer()
        data['answers'] = {question: data['answers'][question]}
        return httpx.Response(200, json=data)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await DecisionService(settings(), client).decide_turn_taking(
            'Mm-hmm.', {'transcript_final': True}, phase=phase, generation=1)
    assert result['status'] == 'available'
    other = 'overlap_intent' if phase == 'endpoint' else 'turn_complete'
    assert result[other] is None


@pytest.mark.asyncio
async def test_transport_warmup_is_bounded_and_not_a_model_readiness_claim():
    async def handle(request):
        assert request.method == 'HEAD'
        assert request.headers['Authorization'] == 'Bearer synthetic-secret'
        assert not request.content
        return httpx.Response(400)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        service = DecisionService(settings(), client)
        assert hasattr(service, 'warm_transport'), 'Optional connection warmup is missing'
        result = await service.warm_transport()
    assert result['status'] == 'transport_response' and result['http_status'] == 400
    assert 'ready' not in result


@pytest.mark.asyncio
async def test_failed_transport_warmup_does_not_fail_a_subsequent_model_call():
    async def handle(request):
        if request.method == 'HEAD':
            raise httpx.ConnectError('synthetic-connect-error')
        return httpx.Response(200, json=answer())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        service = DecisionService(settings(), client)
        assert hasattr(service, 'warm_transport'), 'Optional connection warmup is missing'
        assert (await service.warm_transport())['status'] == 'unavailable'
        result = await service.decide_turn_taking('What are your opening hours?', {}, phase='endpoint', generation=1)
    assert result['status'] == 'available'
