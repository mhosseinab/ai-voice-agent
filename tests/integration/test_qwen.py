"""Qwen EU configuration and real SDK serialization against an HTTP mock, not live provider proof."""
import json

import httpx
import httpx2
from pydantic_ai import CancellationToken
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider
from pydantic_ai.usage import RunUsage
import pytest
from pydantic import ValidationError

from voice_agent.config import Settings
from voice_agent.conversation import Conversation, ConversationDeps


def eu_settings(**overrides):
    values = dict(_env_file=None, conversation_provider="qwen", qwen_workspace_id="llm-test", qwen_api_key="private-qwen-test-key", qwen_eu_scope_confirmed=True)
    values.update(overrides)
    return Settings(**values)


def test_qwen_uses_only_frankfurt_and_keeps_credentials_private():
    settings = eu_settings()
    assert settings.qwen_base_url == "https://llm-test.eu-central-1.maas.aliyuncs.com/compatible-mode/v1"
    model = Conversation(settings)._model()
    assert model.model_name == "qwen3.8-flash"
    assert "private-qwen-test-key" not in json.dumps(settings.safe_config())
    assert "private-qwen-test-key" not in repr(settings)
    assert settings.safe_config()["conversation_provider"] == "qwen"
    with pytest.raises(ValidationError):
        eu_settings(qwen_workspace_id="https://outside.example/path")


def test_qwen_rejects_unconfirmed_eu_scope_before_creating_a_provider():
    settings = Settings(_env_file=None, conversation_provider="qwen", qwen_workspace_id="llm-test", qwen_api_key="private-qwen-test-key")
    with pytest.raises(ValueError, match="EU"):
        Conversation(settings)._model()


def test_explicit_global_scope_accepts_frankfurt_without_claiming_eu_residency():
    settings = eu_settings(qwen_eu_scope_confirmed=False, qwen_inference_scope="global",
                           speech_provider="qwen", qwen_speech_workspace_id="ws-singapore",
                           qwen_speech_api_key="private-singapore-test-key")
    assert settings.conversation_configured
    assert Conversation(settings)._model().model_name == "qwen3.8-flash"
    assert settings.qwen_speech_ws_url == "wss://ws-singapore.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference"
    safe = settings.safe_config()
    assert safe["qwen_inference_scope"] == "global" and not safe["qwen_eu_scope_confirmed"]
    assert safe["speech_region"] == "ap-southeast-1"
    assert "private-singapore-test-key" not in repr(settings) + json.dumps(safe)


@pytest.mark.asyncio
async def test_qwen_stream_keeps_business_tools_in_pydanticai(monkeypatch):
    requests = []
    def handle(request):
        body = json.loads(request.content)
        requests.append((str(request.url), body))
        assert request.headers["authorization"] == "Bearer private-qwen-test-key"
        assert body["enable_thinking"] is False
        if len(requests) == 1:
            chunks = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": 0, "id": "call-hours", "type": "function", "function": {"name": "get_business_info", "arguments": '{"topic":"hours"}'}}]}, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            ]
        else:
            chunks = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "We are open weekdays."}, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
        chunks.append({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})
        events = [{"id": "test-chat", "object": "chat.completion.chunk", "created": 1, "model": "qwen3.8-flash", **chunk} for chunk in chunks]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content="".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n")
    topics = []
    async def lookup(topic):
        topics.append(topic)
        return {"known": True, "information": "Weekdays"}
    async def no_callback(*args):
        raise AssertionError("No callback should run")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        def provider(name, **kwargs):
            return OpenAICompatibleProvider(name, http_client=client, **kwargs)
        monkeypatch.setattr("voice_agent.conversation.OpenAICompatibleProvider", provider)
        driver = Conversation(eu_settings())
        usage = RunUsage()
        reply = "".join([chunk async for chunk in driver.run_conversation("When are you open?", {}, ConversationDeps(lookup, no_callback), CancellationToken(), usage)])
    assert reply == "We are open weekdays."
    assert topics == ["hours"] and len(requests) == 2
    assert usage.input_tokens == 200 and usage.output_tokens == 40
    assert all(url == "https://llm-test.eu-central-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions" for url, _ in requests)


@pytest.mark.asyncio
async def test_qwen_eu_model_check_parses_native_schema_and_never_uses_another_region():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "tools/qwen_eu_check.py"
    spec = importlib.util.spec_from_file_location("qwen_eu_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    def handle(request):
        calls.append(request)
        assert request.url.host == "llm-test.eu-central-1.maas.aliyuncs.com"
        assert request.url.path == "/api/v1/models"
        assert request.url.params["service_site"] == "european-union"
        model = request.url.params["model"]
        models = [{"model": model}] if model == "qwen3.8-flash" else []
        return httpx.Response(200, json={"success": True, "output": {"total": len(models), "models": models}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        report = await module.check_availability(eu_settings(), client)
    assert len(calls) == 3 and not report["passed"]
    assert report["models"]["conversation"]["eu_available"]
    assert not report["models"]["asr"]["eu_available"]
    assert not report["live_audio_verified"]
    assert "private-qwen-test-key" not in json.dumps(report)


@pytest.mark.asyncio
async def test_qwen_does_not_forward_audio_to_gemini_decisions():
    from voice_agent.decisions import DecisionService
    async def unexpected(request):
        raise AssertionError("EU audio must not be sent to the Gemini worker")
    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        decisions = DecisionService(eu_settings(), client=client)
        result = await decisions.decide_audio(bytes(640), 16000, 4, [])
    assert result["status"] == "unavailable" and result["frustration_score"] is None
    assert result["source_turn"] == 4


def test_qwen_live_admission_stays_blocked_without_eu_speech_integration():
    from fastapi.testclient import TestClient
    from voice_agent.main import create_app
    with TestClient(create_app(eu_settings(mode="live", operator_token="test-operator", database_path=":memory:"))) as client:
        health = client.get("/health/ready").json()
        assert not health["ready"] and not health["components"]["speech"]["ready"]
        assert health["components"]["conversation"]["configured"]
        assert client.post("/auth/login", json={"token": "test-operator"}).status_code == 200
        assert client.post("/sessions", json={}).status_code == 503
