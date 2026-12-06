from __future__ import annotations

import asyncio
import base64
from functools import partial
from types import SimpleNamespace
from xml.etree import ElementTree

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from twilio.request_validator import RequestValidator

from voice_agent.config import Settings
from voice_agent.protocol import AudioPacket
from voice_agent.security import issue_credential, verify_credential
from voice_agent.telephony import MarkLedger, build_twiml, public_url, validate_signature

from test_api import FakePipeline, make_app

PUBLIC = "https://voice.example"
CALL = "CA" + "a" * 32
STREAM = "MZ" + "b" * 32


def phone_settings():
    return Settings(_env_file=None, mode="live", conversation_provider="gemini", operator_token="operator", gemini_api_key="configured-test-key",
                    speech_worker_token="worker-token", public_base_url=PUBLIC, telephony_enabled=True,
                    phone_minute_usd=0.05, twilio_account_sid="AC" + "1" * 32, twilio_auth_token="twilio-test-secret",
                    twilio_number="+43123456789", twilio_allowed_numbers=["+436601234567", "+436609876543"], gpu_hourly_usd=0)


def signed(settings, path, params, websocket=False):
    url = public_url(settings, path, websocket=websocket)
    return {"x-twilio-signature": RequestValidator(settings.twilio_auth_token).compute_signature(url, params)}


def inbound_params(settings, **overrides):
    return {"AccountSid": settings.twilio_account_sid, "To": settings.twilio_number, "From": "+436601234567", "CallSid": CALL, **overrides}


@pytest.fixture
def phone(monkeypatch):
    import voice_agent.pipeline as pipeline
    monkeypatch.setattr(pipeline, "AudioPipeline", FakePipeline)
    settings = phone_settings()
    app, manager = make_app(settings)
    with TestClient(app, base_url=PUBLIC, headers={"authorization": "Bearer operator"}) as client:
        yield SimpleNamespace(settings=settings, app=app, manager=manager, client=client)


def create_phone_session(phone):
    session = phone.client.portal.call(partial(phone.manager.create, transport="phone", mode="live"))
    session.phone_call_sid = CALL
    return session


def start_event(settings, session, credential=None):
    return {"event": "start", "sequenceNumber": "1", "streamSid": STREAM,
            "start": {"accountSid": settings.twilio_account_sid, "callSid": CALL, "streamSid": STREAM,
                      "customParameters": {"session_id": session.id, "credential": credential or issue_credential(settings, session.id, "telephony")},
                      "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1}}}


async def wait_connected(session):
    for _ in range(100):
        if session.capture_enabled:
            return
        await asyncio.sleep(0.001)
    raise AssertionError("Phone pipeline did not start")


def test_clear_returned_marks_are_never_counted_as_heard():
    ledger = MarkLedger()
    ledger.sent("old-first", 1, 1, 480, False)
    ledger.sent("old-complete", 1, 1, 24000, True)
    ledger.clear()
    assert ledger.acknowledge("old-complete") is None
    assert ledger.acknowledge("old-first") is None
    ledger.sent("new", 2, 1, 24000, True)
    result = ledger.acknowledge("new")
    assert result["completed"] and result["generation_id"] == 2
    assert ledger.acknowledge("new") is None


def test_signature_uses_canonical_public_origin_and_twiml_keeps_token_out_of_url():
    settings = phone_settings()
    params = inbound_params(settings)
    signature = signed(settings, "/telephony/inbound", params)["x-twilio-signature"]
    assert validate_signature(settings, "/telephony/inbound", signature, params)
    assert not validate_signature(settings, "/telephony/inbound", signature, {**params, "To": "+441111111111"})
    assert not validate_signature(settings, "/wrong-path", signature, params)
    for websocket in (True, False):
        upgrade = signed(settings, "/telephony/media", {}, websocket=websocket)["x-twilio-signature"]
        assert validate_signature(settings, "/telephony/media", upgrade, {}, websocket=True)
    xml = ElementTree.fromstring(build_twiml(settings, "phone-session"))
    stream = xml.find("Connect/Stream")
    assert stream.attrib["url"] == "wss://voice.example/telephony/media"
    values = {node.attrib["name"]: node.attrib["value"] for node in stream.findall("Parameter")}
    assert verify_credential(settings, values["credential"], "phone-session", "telephony")
    assert xml.find("Hangup") is not None


def test_signed_inbound_checks_account_number_and_deduplicates_call(phone):
    client, settings = phone.client, phone.settings
    params = inbound_params(settings)
    assert client.post("/telephony/inbound", data=params).status_code == 403
    for bad in ({"AccountSid": "AC" + "2" * 32}, {"To": "+441111111111"}):
        invalid = {**params, **bad}
        assert client.post("/telephony/inbound", data=invalid, headers=signed(settings, "/telephony/inbound", invalid)).status_code == 403
    first = client.post("/telephony/inbound", data=params, headers=signed(settings, "/telephony/inbound", params))
    repeat = client.post("/telephony/inbound", data=params, headers=signed(settings, "/telephony/inbound", params))
    assert first.status_code == 200 and first.text == repeat.text
    assert len(phone.manager.sessions) == 1
    assert "credential" not in str(phone.manager.store.tool_runs(next(iter(phone.manager.sessions))))
    different = {**params, "CallSid": "CA" + "c" * 32}
    busy = client.post("/telephony/inbound", data=different, headers=signed(settings, "/telephony/inbound", different))
    assert ElementTree.fromstring(busy.text).find("Reject").attrib["reason"] == "busy"


@pytest.mark.asyncio
async def test_concurrent_retried_inbound_request_creates_exactly_one_session():
    settings = phone_settings()
    app, manager = make_app(settings)
    async def slow_health():
        await asyncio.sleep(0.01)
        return {"ready": True, "output_sample_rate": 24000}
    manager.speech.health = slow_health
    params = inbound_params(settings)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=PUBLIC) as client:
            responses = await asyncio.gather(*[client.post("/telephony/inbound", data=params, headers=signed(settings, "/telephony/inbound", params)) for _ in range(3)])
        assert len({r.text for r in responses}) == 1
        assert len(manager.sessions) == 1
    finally:
        await manager.close()
        manager.store.close()


def test_invalid_media_credential_cannot_stop_the_target_session(phone):
    session = create_phone_session(phone)
    headers = signed(phone.settings, "/telephony/media", {}, websocket=True)
    with phone.client.websocket_connect("/telephony/media", headers=headers) as ws:
        ws.send_json(start_event(phone.settings, session, credential="invalid"))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4403
    assert not session.ended and not session.audio_connected
    with pytest.raises(WebSocketDisconnect) as exc:
        with phone.client.websocket_connect("/telephony/media", headers={"x-twilio-signature": "invalid"}):
            pass
    assert exc.value.code == 4403 and not session.ended


def test_duplicate_media_stream_cannot_stop_existing_authorized_stream(phone):
    session = create_phone_session(phone)
    headers = signed(phone.settings, "/telephony/media", {}, websocket=True)
    start = start_event(phone.settings, session)
    with phone.client.websocket_connect("/telephony/media", headers=headers) as first:
        first.send_json(start)
        phone.client.portal.call(wait_connected, session)
        with phone.client.websocket_connect("/telephony/media", headers=headers) as duplicate:
            duplicate.send_json(start)
            with pytest.raises(WebSocketDisconnect) as exc:
                duplicate.receive_json()
            assert exc.value.code == 4403
        assert not session.ended and session.audio_connected
        first.send_json({"event": "stop", "sequenceNumber": "3", "streamSid": STREAM})
        with pytest.raises(WebSocketDisconnect):
            first.receive_json()
    assert session.ended


def test_oversized_media_audio_is_bounded_and_ends_the_authenticated_session(phone):
    session = create_phone_session(phone)
    headers = signed(phone.settings, "/telephony/media", {}, websocket=True)
    with phone.client.websocket_connect("/telephony/media", headers=headers) as ws:
        ws.send_json(start_event(phone.settings, session))
        phone.client.portal.call(wait_connected, session)
        ws.send_json({"event": "media", "streamSid": STREAM, "sequenceNumber": "2",
                      "media": {"track": "inbound", "payload": base64.b64encode(bytes(1601)).decode()}})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert session.ended


def test_sender_failure_cancels_blocked_media_receiver(phone, monkeypatch):
    from pipecat.frames.frames import OutputAudioRawFrame
    from pipecat.serializers.twilio import TwilioFrameSerializer
    original = TwilioFrameSerializer.serialize
    async def fail_output(self, frame):
        if isinstance(frame, OutputAudioRawFrame):
            raise ValueError("Simulated serializer failure")
        return await original(self, frame)
    monkeypatch.setattr(TwilioFrameSerializer, "serialize", fail_output)
    session = create_phone_session(phone)
    headers = signed(phone.settings, "/telephony/media", {}, websocket=True)
    async def queue_audio():
        await wait_connected(session)
        await session.audio_queue.put(AudioPacket(2, session.generation, 1, 0, 0, 24000, bytes(960), 1))
    with phone.client.websocket_connect("/telephony/media", headers=headers) as ws:
        ws.send_json(start_event(phone.settings, session))
        phone.client.portal.call(queue_audio)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert session.ended


class FakeHttp:
    instances = []
    def __init__(self, **kwargs):
        self.closed = False
        self.instances.append(self)
    async def close(self):
        self.closed = True


def fake_twilio(monkeypatch, *, fail=False):
    import voice_agent.telephony as telephony
    calls = []
    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.calls = self
        async def create_async(self, **kwargs):
            calls.append(kwargs)
            if fail:
                raise TimeoutError("Ambiguous remote outcome")
            return SimpleNamespace(sid=CALL, status="queued")
    monkeypatch.setattr(telephony, "Client", FakeClient)
    monkeypatch.setattr(telephony, "AsyncTwilioHttpClient", FakeHttp)
    return calls


def test_outbound_requires_allowed_number_and_confirmation_and_is_idempotent(phone, monkeypatch):
    calls = fake_twilio(monkeypatch)
    payload = {"to": "+436601234567", "confirmed": True, "request_id": "request_1234567890"}
    assert phone.client.post("/telephony/outbound", json={**payload, "confirmed": False}).status_code == 403
    assert phone.client.post("/telephony/outbound", json={**payload, "confirmed": "true"}).status_code == 422
    assert phone.client.post("/telephony/outbound", json={**payload, "to": "+441234567890"}).status_code == 403
    first = phone.client.post("/telephony/outbound", json=payload)
    assert first.status_code == 200 and first.json()["call_sid"] == CALL
    again = phone.client.post("/telephony/outbound", json=payload)
    assert again.status_code == 200 and again.json()["session_id"] == first.json()["session_id"]
    assert len(calls) == 1 and FakeHttp.instances[-1].closed
    assert calls[0]["status_callback"].startswith(PUBLIC + "/telephony/status/")
    assert phone.client.post("/telephony/outbound", json={**payload, "to": "+436609876543"}).status_code == 409


def test_ambiguous_outbound_result_never_triggers_automatic_redial(phone, monkeypatch):
    calls = fake_twilio(monkeypatch, fail=True)
    payload = {"to": "+436601234567", "confirmed": True, "request_id": "request_1234567890"}
    assert phone.client.post("/telephony/outbound", json=payload).status_code == 502
    retry = phone.client.post("/telephony/outbound", json=payload)
    assert retry.status_code == 200 and retry.json()["status"] == "outcome_unknown"
    assert len(calls) == 1
    assert next(iter(phone.manager.sessions.values())).ended


def test_durable_outbound_idempotency_searches_beyond_recent_100_sessions(phone, monkeypatch):
    calls = fake_twilio(monkeypatch)
    store = phone.manager.store
    store.create_session("old", "phone", "live", {})
    store.create_completed_tool_run("old", "outbound_call", {"to": "+436601234567"}, "dial:request_1234567890",
                                   {"session_id": "old", "to": "+436601234567", "status": "completed", "request_id": "request_1234567890", "call_sid": CALL})
    store.end_session("old", "completed")
    for n in range(110):
        store.create_session(f"later-{n}", "browser", "demo", {})
        store.end_session(f"later-{n}", "completed")
    result = phone.client.post("/telephony/outbound", json={"to": "+436601234567", "confirmed": True, "request_id": "request_1234567890"})
    assert result.status_code == 200 and result.json()["session_id"] == "old"
    assert calls == []


def test_status_signature_and_call_binding_prevent_cross_call_stop(phone):
    session = create_phone_session(phone)
    path = f"/telephony/status/{session.id}"
    params = inbound_params(phone.settings, CallSid="CA" + "d" * 32, CallStatus="completed")
    assert phone.client.post(path, data=params, headers=signed(phone.settings, path, params)).status_code == 403
    assert not session.ended
    params["CallSid"] = CALL
    assert phone.client.post(path, data=params, headers=signed(phone.settings, path, params)).status_code == 204
    assert session.ended


def test_insufficient_initial_phone_budget_blocks_dialing(phone, monkeypatch):
    calls = fake_twilio(monkeypatch)
    phone.settings.max_session_cost_usd = 0.04
    result = phone.client.post("/telephony/outbound", json={"to": "+436601234567", "confirmed": True, "request_id": "request_1234567890"})
    assert result.status_code == 429 and calls == []
