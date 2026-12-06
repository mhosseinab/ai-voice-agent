"""HTTP contract tests with labeled synthetic responses; no provider inference."""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import httpx
import pytest

from voice_agent.decisions import BUSINESS_QUESTIONS, DecisionService


def settings():
    return SimpleNamespace(
        conversation_provider="qwen", speech_worker_url="http://unused-worker",
        speech_worker_token="unused-worker-token", decision_deadline_seconds=0.05,
        qwen_speech_api_key="private-synthetic-key", qwen_decision_model="decision-model",
        qwen_speech_base_url="https://ws-synthetic.ap-southeast-1.maas.aliyuncs.com/api/v1",
    )


def response():
    return {
        "model": "decision-model", "usage": {"input_tokens": 123},
        "answers": {
            "intent": {"type": "choice", "choice": "callback", "confidence": .77,
                       "probabilities": {"callback": .8, "business_information": .1,
                                         "human_handoff": .05, "other": .05}},
            "human_requested": {"type": "noul", "noul": .04},
            "needs_clarification": {"type": "noul", "noul": .7},
        },
    }


@pytest.mark.asyncio
async def test_native_singapore_transcript_contract_keeps_acoustic_values_null():
    async def handle(request):
        assert str(request.url) == "https://ws-synthetic.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/systemone"
        assert request.headers["Authorization"] == "Bearer private-synthetic-key"
        data = json.loads(request.content)
        assert data["state"]["caller_transcript"] == "Please call me back."
        assert data["questions"] == BUSINESS_QUESTIONS
        assert "pcm_base64" not in data
        return httpx.Response(200, json=response())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await DecisionService(settings(), client).decide_transcript("Please call me back.", 7, [])
    assert result["status"] == "unavailable" and result["evidence"] is None
    assert result["frustration_score"] is None and result["frustration_value"] is None
    assert not result["playful_allowed"]
    assert result["source_turn"] == 7 and result["input_tokens"] == 123
    business = result["business_decision"]
    assert business["status"] == "available" and business["input_kind"] == "transcript"
    assert business["source_turn"] == 7 and business["region"] == "ap-southeast-1"
    assert business["intent"]["confidence"] == .77
    assert business["intent"]["probabilities"]["callback"] == .8
    assert business["human_requested"] == {"probability_yes": .04}
    assert business["needs_clarification"] == {"probability_yes": .7}
    assert "private-synthetic-key" not in json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["boolean_probability", "invalid_distribution", "unknown_intent", "wrong_model"])
async def test_malformed_native_answers_remain_unavailable_and_retain_reported_usage(fault):
    data = copy.deepcopy(response())
    if fault == "boolean_probability":
        data["answers"]["human_requested"]["noul"] = True
    elif fault == "invalid_distribution":
        data["answers"]["intent"]["probabilities"]["callback"] = .1
    elif fault == "unknown_intent":
        data["answers"]["intent"]["choice"] = "save_callback_now"
    else:
        data["model"] = "other-model"
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))) as client:
        result = await DecisionService(settings(), client).decide_transcript("Call me back.", 3, [])
    assert result["business_decision"]["status"] == "unavailable"
    assert result["business_decision"]["reason"] == "malformed_decision_response"
    assert result["input_tokens"] == 123
    assert result["frustration_score"] is None


@pytest.mark.asyncio
async def test_transcript_timeout_and_cancellation_do_not_create_decisions():
    started = asyncio.Event()
    async def slow(_):
        started.set()
        await asyncio.sleep(10)
        return httpx.Response(200, json=response())
    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        service = DecisionService(settings(), client)
        result = await service.decide_transcript("Test.", 1, [])
        assert result["business_decision"]["reason"] == "decision_timeout"
        started.clear()
        task = asyncio.create_task(service.decide_transcript("Test.", 2, []))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_missing_transcript_does_not_call_provider_or_forward_audio():
    def unexpected(_):
        raise AssertionError("Provider must not receive empty evidence or caller audio")
    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        service = DecisionService(settings(), client)
        assert (await service.decide_transcript("  ", 2, []))["business_decision"]["status"] == "unavailable"
        assert (await service.decide_audio(b"private audio", 16000, 2, []))["frustration_score"] is None


def acknowledgment_response():
    data = response()
    data["answers"]["acknowledgment"] = {
        "type": "choice", "choice": "detail", "confidence": .83,
        "probabilities": {"none": .02, "clarification": .02, "detail": .94, "situation": .02},
    }
    return data


@pytest.mark.asyncio
async def test_contextual_acknowledgment_shares_existing_native_call_and_preserves_probabilities():
    config = settings()
    config.response_acknowledgments_enabled = True
    requests = []

    async def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=acknowledgment_response())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await DecisionService(config, client).decide_transcript(
            "I need a small portfolio site with a gallery and booking details.", 9,
            [{"role": "assistant", "text": "What do you need the website to do?"}],
        )
    assert len(requests) == 1, "Acknowledgment must not add another provider round trip"
    assert set(requests[0]["questions"]) == set(BUSINESS_QUESTIONS) | {"acknowledgment"}
    question = requests[0]["questions"]["acknowledgment"]
    assert question["type"] == "choice"
    assert set(question["criteria"]) == {"none", "clarification", "detail", "situation"}
    assert requests[0]["state"]["context"][0]["text"] == "What do you need the website to do?"
    business = result["business_decision"]
    assert business["question_set_version"] == "business-transcript-v2"
    assert business["acknowledgment"] == {
        "choice": "detail", "confidence": .83,
        "probabilities": {"none": .02, "clarification": .02, "detail": .94, "situation": .02},
    }
    assert result["input_tokens"] == 123 and result["evidence"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["missing", "boolean", "bad_sum", "not_max", "unknown", "bad_confidence"])
async def test_bad_acknowledgment_fails_silent_without_losing_valid_business_decision(fault):
    config = settings()
    config.response_acknowledgments_enabled = True
    data = acknowledgment_response()
    ack = data["answers"]["acknowledgment"]
    if fault == "missing":
        del data["answers"]["acknowledgment"]
    elif fault == "boolean":
        ack["probabilities"]["detail"] = True
    elif fault == "bad_sum":
        ack["probabilities"]["detail"] = .5
    elif fault == "not_max":
        ack["choice"] = "none"
    elif fault == "unknown":
        ack["choice"] = "save_callback"
    else:
        ack["confidence"] = 2
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))) as client:
        result = await DecisionService(config, client).decide_transcript("Caller details.", 9, [])
    business = result["business_decision"]
    assert business["status"] == "available"
    assert business["acknowledgment"] is None
    assert business["intent"]["choice"] == "callback"
    assert result["input_tokens"] == 123 and result["evidence"] is None
