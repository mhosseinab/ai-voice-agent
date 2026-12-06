from __future__ import annotations

import asyncio
from functools import partial
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from voice_agent.config import Settings
from voice_agent.engine import SessionManager
from voice_agent.main import create_app, next_audio_deadline
from voice_agent.protocol import AudioPacket, pack_audio
from voice_agent.security import issue_credential
from voice_agent.speech import Waveform
from voice_agent.store import Store

ORIGIN = "http://localhost:8000"


def test_audio_pacing_does_not_accumulate_per_packet_scheduling_overhead():
    deadline = now = 0.0
    for _ in range(500):
        # Simulated 1-ms scheduling/send overhead on each 20-ms packet.
        now = max(now, deadline) + .001
        deadline = next_audio_deadline(deadline, now, .02)
    assert deadline == pytest.approx(10.0)
    assert now < 10.0
    # A long provider stall must not trigger an unbounded backlog burst.
    deadline = next_audio_deadline(deadline, 30.0, .02)
    assert 29.88 <= deadline <= 30.02


class FakeSpeech:
    async def health(self):
        return {"ready": True, "output_sample_rate": 24000}
    async def transcribe(self, pcm, job):
        return {"text": "Hello"}
    async def synthesize(self, text, job):
        return Waveform(bytes(960), 24000, 1)
    async def cancel(self, job):
        pass
    async def close(self):
        pass


class FakeDecisions:
    async def decide_audio(self, *args):
        return {"status": "unavailable", "input_tokens": 0}
    async def close(self):
        pass


class FakeConversation:
    async def run_conversation(self, text, context, deps, cancellation, usage):
        yield "A short live test response. "
    async def summarize(self, evidence, usage):
        return {"customer_request": "Test", "actions_taken": [], "outcome": "Test", "unresolved_items": [], "next_steps": []}


class FakePipeline:
    instances = []
    def __init__(self, session):
        from voice_agent.pipeline import BrowserFrameSerializer
        self.session = session
        self.serializer = BrowserFrameSerializer()
        self.resets = 0
        self.closed = False
        self.frames = []
        self.instances.append(self)
    async def start(self):
        pass
    async def reset_capture(self):
        self.resets += 1
    async def close(self):
        self.closed = True
    async def feed(self, frame):
        self.frames.append(frame)


def make_app(settings):
    store = Store(":memory:")
    manager = SessionManager(settings, store, FakeSpeech(), FakeDecisions(), FakeConversation())
    return create_app(settings, manager=manager), manager


@pytest.fixture
def api():
    settings = Settings(_env_file=None, mode="demo", operator_token="test-operator", allowed_origins=[ORIGIN])
    app, manager = make_app(settings)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as client:
        assert client.post("/auth/demo").status_code == 200
        yield SimpleNamespace(client=client, manager=manager, settings=settings)


def ws_args(session):
    return {"subprotocols": ["cadence.v1", "credential." + session["credential"]], "headers": {"origin": ORIGIN}}


def until(ws, event_type, predicate=lambda event: True):
    for _ in range(250):
        value = ws.receive_json()
        if value["event_type"] == event_type and predicate(value):
            return value
    raise AssertionError(f"Expected {event_type} event")


def test_demo_api_websocket_summary_export_and_strict_event_replay(api):
    client = api.client
    health = client.get("/health/ready").json()
    assert health["mode"] == "demo" and health["ready"]
    assert client.post("/sessions", json={}).status_code == 201
    session = client.get("/sessions").json()["sessions"][0]
    credential = client.post(f"/sessions/{session['id']}/credential").json()["credential"]
    record = {"session_id": session["id"], "credential": credential}
    path = f"/ws/sessions/{session['id']}/events"
    with client.websocket_connect(path, **ws_args(record)) as ws:
        ready = until(ws, "session.ready")
        ws.send_json({"event_type": "demo.message", "data": {"text": "What services do you offer?"}})
        transcript = until(ws, "transcript.final")
        assert transcript["data"]["text"] == "What services do you offer?"
        tool = until(ws, "tool.finished")
        assert tool["data"]["status"] == "succeeded"
        phrase = until(ws, "assistant.phrase.ready")
        assert phrase["data"]["simulated"] is True
        assert phrase["data"]["total_samples"] == 0
        until(ws, "session.state", lambda e: e["data"]["status"] == "listening")
        ws.send_json({"event_type": "control.stop", "data": {}})
        until(ws, "session.ended")
    assert client.post(f"/sessions/{session['id']}/stop").json()["status"] == "ended"
    first = client.post(f"/sessions/{session['id']}/summary")
    assert first.status_code == 200 and first.json()["summary"]["simulated"]
    second = client.post(f"/sessions/{session['id']}/summary")
    assert first.json() == second.json()
    export = client.get(f"/sessions/{session['id']}/export")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    data = export.json()
    assert data["session"]["status"] == "ended"
    assert len(data["tool_runs"]) == 1
    assert "versions" in data
    expected = [e for e in data["events"] if e["event_seq"] > ready["event_seq"]]
    with client.websocket_connect(path + f"?after={ready['event_seq']}", **ws_args(record)) as ws:
        replay = [ws.receive_json() for _ in expected]
        assert replay == expected
    assert len(client.get(f"/sessions/{session['id']}/export").json()["tool_runs"]) == 1


def test_auth_origin_cookie_limits_and_duplicate_admission(api):
    client = api.client
    assert client.post("/sessions", json={}, headers={"origin": "https://evil.example"}).status_code == 403
    first = client.post("/sessions", json={}).json()
    assert client.post("/sessions", json={}).status_code == 409
    assert client.post(f"/sessions/{first['session_id']}/summary").status_code == 409
    assert client.get("/sessions").headers["cache-control"] == "no-store"
    client.post("/auth/logout")
    assert client.get("/sessions").status_code == 401
    assert client.post("/auth/login", json={"token": "wrong"}).status_code == 401
    response = client.post("/auth/login", json={"token": "test-operator"})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=strict" in response.headers["set-cookie"]
    assert client.get("/sessions").status_code == 200


def test_remote_demo_bootstrap_is_rejected_and_external_tls_cookie_is_secure():
    settings = Settings(_env_file=None, operator_token="test-operator", public_base_url="https://voice.example")
    app, _ = make_app(settings)
    with TestClient(app, base_url=ORIGIN, client=("203.0.113.2", 5000)) as client:
        assert client.post("/auth/demo").status_code == 403
        response = client.post("/auth/login", json={"token": "test-operator"})
        assert response.status_code == 200 and "; Secure" in response.headers["set-cookie"]


def test_ws_rejects_wrong_origin_foreign_expired_or_missing_credentials(api, monkeypatch):
    record = api.client.post("/sessions", json={}).json()
    path = f"/ws/sessions/{record['session_id']}/events"
    invalid = [
        {**ws_args(record), "headers": {"origin": "https://evil.example"}},
        {**ws_args(record), "headers": {}},
        {"headers": {"origin": ORIGIN}, "subprotocols": ["cadence.v1"]},
        ws_args({"credential": issue_credential(api.settings, "different-session")}),
    ]
    with monkeypatch.context() as m:
        m.setattr("voice_agent.security.time.time", lambda: 1000)
        expired = issue_credential(api.settings, record["session_id"])
    invalid.append(ws_args({"credential": expired}))
    for options in invalid:
        with pytest.raises(WebSocketDisconnect) as exc:
            with api.client.websocket_connect(path, **options):
                pass
        assert exc.value.code == 4401
    assert not api.manager.sessions[record["session_id"]].ended


def test_invalid_control_is_rejected_and_last_event_disconnect_pauses_capture(api):
    record = api.client.post("/sessions", json={}).json()
    path = f"/ws/sessions/{record['session_id']}/events"
    with api.client.websocket_connect(path, **ws_args(record)) as ws:
        until(ws, "session.ready")
        for data in [
            {"event_type": "control.mute", "data": {"muted": "false"}},
            {"event_type": "playback.progress", "data": {"generation_id": True, "phrase_id": 1, "samples_played": 9}},
            {"event_type": "playback.cleared", "data": {"generation_id": 0, "client_time_ms": float("nan")}},
            {"event_type": "tool.execute", "data": {}},
        ]:
            ws.send_json(data)
            assert until(ws, "error")["data"]["code"] == "invalid_control"
        ws.send_json({"event_type": "control.resume", "data": {}})
        until(ws, "session.state", lambda e: e["data"]["status"] == "listening")
    current = api.client.get(f"/sessions/{record['session_id']}").json()
    assert current["state"] == "paused"
    session = api.manager.sessions[record["session_id"]]
    assert not session.capture_enabled
    with api.client.websocket_connect(path, **ws_args(record)) as ws:
        until(ws, "playback.clear", lambda e: e["data"]["reason"] == "event_connection_lost")
        assert not session.capture_enabled
        ws.send_json({"event_type": "control.resume", "data": {}})
        until(ws, "session.state", lambda e: e["event_seq"] > current["last_event_seq"] and e["data"]["status"] == "listening")
        assert session.capture_enabled


def test_live_audio_mute_resume_reset_and_disconnect_cancel(monkeypatch):
    import voice_agent.pipeline as pipeline
    monkeypatch.setattr(pipeline, "AudioPipeline", FakePipeline)
    settings = Settings(_env_file=None, mode="live", conversation_provider="gemini", operator_token="operator", gemini_api_key="configured-test-key",
                        speech_worker_token="worker-token", allowed_origins=[ORIGIN], gpu_hourly_usd=0)
    app, manager = make_app(settings)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/auth/login", json={"token": "operator"}).status_code == 200
        record = client.post("/sessions", json={}).json()
        sid = record["session_id"]
        with client.websocket_connect(f"/ws/sessions/{sid}/events", **ws_args(record)) as events:
            until(events, "session.ready")
            with client.websocket_connect(f"/ws/sessions/{sid}/audio", **ws_args(record)) as audio:
                events.send_json({"event_type": "control.resume", "data": {}})
                until(events, "session.state", lambda e: e["data"]["status"] == "listening")
                audio.send_bytes(pack_audio(AudioPacket(1, 0, 0, 0, 0, 16000, bytes(640))))
                events.send_json({"event_type": "control.mute", "data": {"muted": True}})
                until(events, "session.state", lambda e: e["data"].get("muted") is True)
                events.send_json({"event_type": "control.resume", "data": {}})
                until(events, "session.state", lambda e: e["data"].get("muted") is False)
                assert manager.sessions[sid].capture_enabled
                assert not manager.sessions[sid].muted
                assert FakePipeline.instances[-1].resets >= 2
            until(events, "playback.clear", lambda e: e["data"]["reason"] == "audio_connection_lost")
            assert not manager.sessions[sid].capture_enabled
            assert manager.sessions[sid].paused


def test_binary_control_socket_message_closes_cleanly(api):
    record = api.client.post("/sessions", json={}).json()
    with api.client.websocket_connect(f"/ws/sessions/{record['session_id']}/events", **ws_args(record)) as ws:
        until(ws, "session.ready")
        ws.send_bytes(b"invalid")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1003
