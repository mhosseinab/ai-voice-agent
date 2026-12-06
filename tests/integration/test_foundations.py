from __future__ import annotations

import json
import sqlite3
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

from voice_agent.business import BusinessTools
from voice_agent.config import ROOT, Settings
from voice_agent.protocol import AudioPacket, HEADER_SIZE, MAX_PACKET_BYTES, ProtocolError, pack_audio, unpack_audio
from voice_agent.security import issue_credential, valid_origin, verify_credential, verify_operator
from voice_agent.store import IdempotencyConflict, Store


@pytest.fixture
def settings():
    return Settings(_env_file=None, session_secret="test-secret-with-at-least-thirty-two-bytes", operator_token="operator-test-value")


@pytest.fixture
def store(tmp_path):
    instance = Store(tmp_path / "events.sqlite3")
    instance.create_session("session-a", "browser", "demo", {})
    yield instance
    instance.close()


@pytest.fixture
def business(store):
    return BusinessTools(store, ROOT / "data" / "business.json")


def test_binary_protocol_matches_fixed_cross_language_vector():
    header = bytes.fromhex("43564149 01 02 0001 00000003 00000007 00000009 00000140 00005dc0")
    assert len(header) == HEADER_SIZE == 28
    wire = header + bytes.fromhex("0080 ff7f 0000")
    expected = AudioPacket(kind=2, generation=3, phrase=7, sequence=9, sample_offset=320, sample_rate=24000, pcm=b"\0\x80\xff\x7f\0\0", flags=1)
    assert unpack_audio(wire) == expected
    assert pack_audio(expected) == wire


@pytest.mark.parametrize("offset,value", [(0, 0), (4, 2), (5, 3), (7, 2)])
def test_rejects_incompatible_audio_headers(offset, value):
    wire = bytearray(pack_audio(AudioPacket(1, 0, 0, 1, 0, 16000, bytes(640))))
    wire[offset] = value
    with pytest.raises(ProtocolError):
        unpack_audio(bytes(wire))


@pytest.mark.parametrize("wire", [b"", b"CVAI", bytes(MAX_PACKET_BYTES + 1)])
def test_rejects_truncated_or_unbounded_frames(wire):
    with pytest.raises(ProtocolError):
        unpack_audio(wire)


def test_rejects_odd_samples_invalid_caller_rate_and_offset_overflow():
    valid = pack_audio(AudioPacket(1, 0, 0, 0, 0, 16000, bytes(640)))
    with pytest.raises(ProtocolError):
        unpack_audio(valid[:-1])
    for packet in (
        AudioPacket(1, 0, 0, 0, 0, 24000, bytes(640)),
        AudioPacket(1, 0, 1, 0, 0, 16000, bytes(640)),
        AudioPacket(2, 0, 1, 0, 0xFFFFFFFF, 24000, bytes(640)),
        AudioPacket(2, -1, 1, 0, 0, 24000, bytes(640)),
    ):
        with pytest.raises(ProtocolError):
            pack_audio(packet)


def test_session_credentials_cannot_cross_sessions_or_scopes(settings, monkeypatch):
    monkeypatch.setattr("voice_agent.security.time.time", lambda: 1000)
    token = issue_credential(settings, "session-a")
    assert verify_credential(settings, token, "session-a")
    assert not verify_credential(settings, token, "session-b")
    assert not verify_credential(settings, token, "session-a", scope="operator")
    assert not verify_credential(settings, token + ".extra", "session-a")
    assert not verify_credential(settings, "x" + token[1:], "session-a")
    monkeypatch.setattr("voice_agent.security.time.time", lambda: 999)
    assert not verify_credential(settings, token, "session-a")
    monkeypatch.setattr("voice_agent.security.time.time", lambda: 1000 + settings.credential_ttl_seconds)
    assert not verify_credential(settings, token, "session-a")


def test_token_signature_uses_constant_length_comparison_and_no_empty_auth(settings):
    assert verify_operator(settings, "operator-test-value")
    assert not verify_operator(settings, "operator-test-valuE")
    assert not verify_operator(settings, None)
    assert not verify_operator(Settings(_env_file=None, operator_token=""), "")
    assert not verify_credential(settings, "not.a.valid.token")


@pytest.mark.parametrize("origin", [None, "", "null", "https://localhost:8000", "http://localhost:8000.evil.test", "http://localhost:8000@evil.test", "http://localhost:8000/path", "http://localhost:8000?evil=1", "http://localhost:8000#x"])
def test_origin_check_rejects_missing_and_confusable_origins(settings, origin):
    assert not valid_origin(settings, origin)


def test_origin_check_accepts_only_exact_scheme_host_port(settings):
    assert valid_origin(settings, "http://localhost:8000")
    assert valid_origin(settings, "http://LOCALHOST:8000")
    assert not valid_origin(settings, "http://localhost:8001")


def test_callback_requires_explicit_confirmation_and_valid_contact(business, store):
    for kwargs in (
        {"confirmed": False}, {"confirmed": "true"},
        {"contact": "12345"}, {"contact": "not-an-email"},
        {"name": "Alex\nAnother"}, {"reason": ""},
    ):
        args = {"session_id": "session-a", "name": "Alex", "contact": "alex@example.com", "reason": "Website redesign", "idempotency_key": "callback-1", "confirmed": True, **kwargs}
        with pytest.raises(ValidationError):
            business.create_callback_request(**args)
    assert store.tool_runs("session-a") == []


def test_callback_confirmation_survives_stop_and_replay_without_duplicate(business, store):
    args = ("session-a", "Alex", "+43 (660) 123-4567", "Website redesign", "callback-1", True)
    created = business.create_callback_request(*args)
    store.end_session("session-a", "interrupted")
    replay = business.create_callback_request(*args)
    assert created["request_id"] == replay["request_id"]
    assert replay["status"] == "saved" and replay["reused"] is True
    assert created["contact"] == "+436601234567"
    assert len(store.tool_runs("session-a")) == 1
    assert store.tool_runs("session-a")[0]["status"] == "succeeded"


def test_changed_callback_arguments_cannot_reuse_key(business, store):
    business.create_callback_request("session-a", "Alex", "alex@example.com", "Website redesign", "callback-1", True)
    with pytest.raises(IdempotencyConflict):
        business.create_callback_request("session-a", "Alex", "someone-else@example.com", "Website redesign", "callback-1", True)
    assert len(store.tool_runs("session-a")) == 1


def test_concurrent_callback_retry_commits_once(business, store):
    def run(_):
        return business.create_callback_request("session-a", "Alex", "alex@example.com", "Website redesign", "callback-1", True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(run, range(20)))
    assert len({result["request_id"] for result in outcomes}) == 1
    assert sum(not result["reused"] for result in outcomes) == 1
    assert len(store.tool_runs("session-a")) == 1


def test_unfinished_callback_does_not_become_a_false_success(business, store):
    store.create_tool_run("session-a", "create_callback_request", {"name": "Alex", "contact": "alex@example.com", "reason": "Website redesign", "confirmed": True}, "callback-1")
    with pytest.raises(ValueError, match="not confirmed"):
        business.create_callback_request("session-a", "Alex", "alex@example.com", "Website redesign", "callback-1", True)
    assert store.tool_runs("session-a")[0]["status"] == "running"


def test_append_rollback_does_not_skip_sequence(store):
    first = store.append_event("session-a", "transcript.final", {"text": "Hello"})
    with pytest.raises(ValueError):
        store.append_event("session-a", "metrics.updated", {"total_cost_usd": float("nan")})
    store._connection.execute("CREATE TRIGGER fail_event BEFORE INSERT ON events WHEN NEW.event_type='fail.test' BEGIN SELECT RAISE(ABORT,'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.append_event("session-a", "fail.test", {})
    second = store.append_event("session-a", "transcript.final", {"text": "Again"})
    assert (first["event_seq"], second["event_seq"]) == (1, 2)
    assert store.events_since("session-a", 1) == [second]


def test_concurrent_events_are_ordered_without_gaps(store):
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: store.append_event("session-a", "test.event", {"n": n}), range(40)))
    assert [event["event_seq"] for event in store.events_since("session-a")] == list(range(1, 41))


def test_restart_ends_dangling_session_and_preserves_completed_business_state(tmp_path):
    path = tmp_path / "recovery.sqlite3"
    first = Store(path)
    first.create_session("previous", "browser", "demo", {})
    tools = BusinessTools(first, ROOT / "data" / "business.json")
    callback = tools.create_callback_request("previous", "Alex", "alex@example.com", "Website redesign", "callback-1", True)
    first.create_tool_run("previous", "get_business_info", {"topic": "hours"}, "read-1")
    first.close()
    second = Store(path)
    try:
        assert second.get_session("previous")["status"] == "ended"
        assert second.get_session("previous")["ended_reason"] == "server_restart"
        completed, pending = second.tool_runs("previous")
        assert completed["status"] == "succeeded"
        assert completed["result"]["request_id"] == callback["request_id"]
        assert pending["status"] == "failed"
        assert second.events_since("previous")[-1]["event_type"] == "session.ended"
        second.create_session("next", "browser", "demo", {})
    finally:
        second.close()


def test_completed_tool_facts_are_immutable(store):
    row, created = store.create_tool_run("session-a", "get_business_info", {"topic": "hours"}, "read-1")
    assert created
    original = store.finish_tool_run(row["id"], {"hours": "09:00–17:00"})
    assert store.finish_tool_run(row["id"], {"hours": "09:00–17:00"}) == original
    with pytest.raises(IdempotencyConflict):
        store.finish_tool_run(row["id"], {"hours": "Open all night"})


def test_cost_ledger_keeps_cumulative_high_water_mark_and_ignores_demo_metrics(store):
    store.append_event("session-a", "metrics.updated", {"total_cost_usd": 0.4})
    store.append_event("session-a", "metrics.updated", {"total_cost_usd": 0.2})
    store.append_event("session-a", "metrics.updated", {"total_cost_usd": 10, "simulated": True})
    assert store.total_cost() == 0.4


def test_exports_exclude_credentials_and_raw_audio_but_keep_usage_counts(store, settings):
    store.append_event("session-a", "test.event", {"input_tokens": 5, "credential": "do-not-persist", "nested": {"api_key": "do-not-persist", "audio_bytes": "do-not-persist", "value": 8}})
    export = store.export_session("session-a")
    assert "do-not-persist" not in json.dumps(export)
    assert export["events"][0]["data"] == {"input_tokens": 5, "nested": {"value": 8}}
    assert settings.operator_token not in json.dumps(settings.safe_config())
    assert settings.session_secret not in repr(settings)


def test_database_enforces_single_active_session(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.create_session("session-b", "phone", "live", {})
    store.end_session("session-a", "completed")
    store.create_session("session-b", "phone", "live", {})


def test_unknown_policy_is_not_invented(business):
    result = business.get_business_info("insurance eligibility")
    assert result["known"] is False and result["information"] is None
    assert business.get_business_info("hours")["known"] is True


def test_dangerous_settings_fail_validation():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, allowed_origins=["*"])
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_session_cost_usd=float("inf"))
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_secret="short")
