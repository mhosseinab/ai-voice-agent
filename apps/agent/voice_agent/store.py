"""SQLite evidence ledger and authoritative tool outcomes.

Transactions are deliberately short and synchronous. No model/network call is
made under the database lock. Use one application process, as the pilot's
session admission and in-memory audio queues are not distributed.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .protocol import PROTOCOL_VERSION

_SECRET_KEYS = {
    "api_key", "gemini_api_key", "google_api_key", "operator_token", "session_secret",
    "speech_worker_token", "twilio_auth_token", "auth_token", "authorization",
    "credential", "credentials", "access_token", "refresh_token", "password", "secret",
    "pcm", "audio_bytes", "raw_audio", "audio_base64",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sanitize_json(value: object) -> object:
    """Drop well-known secret/audio fields, preserving ordinary usage counts."""
    if isinstance(value, dict):
        return {
            str(key): sanitize_json(item) for key, item in value.items()
            if str(key).lower() not in _SECRET_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_json(item) for item in value]
    return value


def _json(value: object) -> str:
    encoded = json.dumps(sanitize_json(value), ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)
    if len(encoded.encode()) > 262_144:
        raise ValueError("One ledger record may not exceed 256 KiB")
    return encoded


class IdempotencyConflict(ValueError):
    pass


class Store:
    def __init__(self, path: str | Path, *, recover: bool = True):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=5)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._connection.execute("PRAGMA busy_timeout=5000")
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.executescript("""
            CREATE TABLE IF NOT EXISTS agent_configuration (
                id INTEGER PRIMARY KEY CHECK(id=1),
                revision INTEGER NOT NULL,
                data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_configuration_draft (
                id INTEGER PRIMARY KEY CHECK(id=1),
                base_revision INTEGER NOT NULL,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_configuration_history (
                revision INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                published_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS session_reviews (
                session_id TEXT PRIMARY KEY REFERENCES sessions(id),
                status TEXT NOT NULL CHECK(status IN ('resolved')),
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                transport TEXT NOT NULL CHECK(transport IN ('browser','phone')),
                mode TEXT NOT NULL CHECK(mode IN ('demo','live')),
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','ended')),
                config TEXT NOT NULL,
                summary TEXT,
                created_at TEXT NOT NULL,
                ended_at TEXT,
                ended_reason TEXT,
                last_seq INTEGER NOT NULL DEFAULT 0,
                total_cost_usd REAL NOT NULL DEFAULT 0 CHECK(total_cost_usd >= 0)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_session
                ON sessions((1)) WHERE status='active';
            CREATE TABLE IF NOT EXISTS events (
                session_id TEXT NOT NULL REFERENCES sessions(id),
                event_seq INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                turn_id INTEGER,
                generation_id INTEGER,
                data TEXT NOT NULL,
                PRIMARY KEY(session_id,event_seq)
            );
            CREATE TABLE IF NOT EXISTS tool_runs (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id),
                name TEXT NOT NULL,
                arguments TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed')),
                result TEXT,
                error TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                UNIQUE(session_id,idempotency_key)
            );
            CREATE INDEX IF NOT EXISTS tool_runs_session ON tool_runs(session_id,started_at);
            CREATE INDEX IF NOT EXISTS tool_runs_lookup ON tool_runs(name,idempotency_key);
            CREATE UNIQUE INDEX IF NOT EXISTS outbound_request_once
                ON tool_runs(idempotency_key) WHERE name='outbound_call';
            CREATE UNIQUE INDEX IF NOT EXISTS inbound_call_once
                ON tool_runs(idempotency_key) WHERE name='inbound_call';
        """)
        if recover:
            self._recover()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield self._connection
            except BaseException:
                self._connection.rollback()
                raise
            else:
                self._connection.commit()

    def _recover(self) -> None:
        with self._transaction() as db:
            now = utc_now()
            rows = db.execute("SELECT id,last_seq FROM sessions WHERE status='active'").fetchall()
            for row in rows:
                seq = row["last_seq"] + 1
                db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?)", (
                    row["id"], seq, "session.ended", now, None, None,
                    _json({"reason": "server_restart"}),
                ))
                db.execute("UPDATE sessions SET status='ended',ended_at=?,ended_reason='server_restart',last_seq=? WHERE id=?", (now, seq, row["id"]))
            db.execute("UPDATE tool_runs SET status='failed',error='Server restarted before tool completion; outcome is not confirmed.',finished_at=? WHERE status='running'", (now,))

    @staticmethod
    def _session(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        result = dict(row)
        result["session_id"] = result["id"]
        result["config"] = json.loads(result["config"])
        result["summary"] = json.loads(result["summary"]) if result["summary"] else None
        result["last_event_seq"] = result["last_seq"]
        return result

    @staticmethod
    def _tool(row: sqlite3.Row) -> dict:
        result = dict(row)
        result["tool_run_id"] = result["id"]
        result["arguments"] = json.loads(result["arguments"])
        result["result"] = json.loads(result["result"]) if result["result"] is not None else None
        return result

    def create_session(self, id: str, transport: str, mode: str, config: dict) -> dict:
        if not isinstance(id, str) or not id or len(id) > 128:
            raise ValueError("Invalid session identifier")
        if transport not in {"browser", "phone"} or mode not in {"demo", "live"}:
            raise ValueError("Invalid session mode or transport")
        encoded = _json(config)
        with self._transaction() as db:
            db.execute("INSERT INTO sessions (id,transport,mode,config,created_at) VALUES (?,?,?,?,?)", (id, transport, mode, encoded, utc_now()))
            return self._session(db.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone())  # type: ignore[return-value]

    def load_agent_configuration(self) -> dict | None:
        with self._lock:
            row = self._connection.execute("SELECT data FROM agent_configuration WHERE id=1").fetchone()
            return json.loads(row["data"]) if row else None

    def save_agent_configuration(self, configuration: dict, *, clear_draft: bool = False, previous: dict | None = None) -> dict:
        """Publish a configuration as the next live revision and keep it in history."""
        with self._transaction() as db:
            row = db.execute("SELECT revision FROM agent_configuration WHERE id=1").fetchone()
            revision = row["revision"] if row else 0
            if configuration["revision"] != revision:
                raise ValueError("Configuration changed in another panel. Reload before saving.")
            saved = {**configuration, "revision": revision + 1}
            encoded = json.dumps(saved, ensure_ascii=False)
            if previous is not None and previous.get("revision") == revision:
                # Keep the version being replaced (including never-saved defaults) restorable.
                db.execute("INSERT OR IGNORE INTO agent_configuration_history VALUES (?,?,?)",
                           (revision, json.dumps(previous, ensure_ascii=False), utc_now()))
            db.execute("INSERT INTO agent_configuration VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data",
                       (saved["revision"], encoded))
            db.execute("INSERT OR REPLACE INTO agent_configuration_history VALUES (?,?,?)", (saved["revision"], encoded, utc_now()))
            if clear_draft:
                db.execute("DELETE FROM agent_configuration_draft WHERE id=1")
            return saved

    def load_configuration_draft(self) -> dict | None:
        with self._lock:
            row = self._connection.execute("SELECT * FROM agent_configuration_draft WHERE id=1").fetchone()
            return {"base_revision": row["base_revision"], "configuration": json.loads(row["data"]),
                    "updated_at": row["updated_at"]} if row else None

    def save_configuration_draft(self, configuration: dict, base_revision: int) -> dict:
        """Store the one working draft. A draft based on an older live revision is rejected."""
        with self._transaction() as db:
            row = db.execute("SELECT revision FROM agent_configuration WHERE id=1").fetchone()
            live = row["revision"] if row else 0
            if base_revision != live:
                raise ValueError("A newer version went live in another window. Reload before editing.")
            now = utc_now()
            db.execute("INSERT INTO agent_configuration_draft VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET base_revision=excluded.base_revision,data=excluded.data,updated_at=excluded.updated_at",
                       (base_revision, json.dumps(configuration, ensure_ascii=False), now))
            return {"base_revision": base_revision, "configuration": configuration, "updated_at": now}

    def discard_configuration_draft(self) -> None:
        with self._transaction() as db:
            db.execute("DELETE FROM agent_configuration_draft WHERE id=1")

    def configuration_history(self, limit: int = 10) -> list[dict]:
        with self._lock:
            return [{"revision": row["revision"], "published_at": row["published_at"]} for row in self._connection.execute(
                "SELECT revision,published_at FROM agent_configuration_history ORDER BY revision DESC LIMIT ?", (max(1, min(int(limit), 50)),))]

    def configuration_revision(self, revision: int) -> dict | None:
        with self._lock:
            row = self._connection.execute("SELECT data FROM agent_configuration_history WHERE revision=?", (int(revision),)).fetchone()
            return json.loads(row["data"]) if row else None

    def get_session(self, id: str) -> dict | None:
        with self._lock:
            return self._session(self._connection.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone())

    def list_sessions(self, limit: int = 20) -> list[dict]:
        limit = max(1, min(int(limit), 100))
        with self._lock:
            return [self._session(row) for row in self._connection.execute("SELECT * FROM sessions ORDER BY created_at DESC,rowid DESC LIMIT ?", (limit,))]  # type: ignore[misc]

    def end_session(self, id: str, reason: str) -> dict:
        with self._transaction() as db:
            db.execute("UPDATE sessions SET status='ended',ended_at=?,ended_reason=? WHERE id=? AND status='active'", (utc_now(), str(reason)[:200], id))
            row = db.execute("SELECT * FROM sessions WHERE id=?", (id,)).fetchone()
            if row is None:
                raise KeyError("Unknown session")
            return self._session(row)  # type: ignore[return-value]

    def append_event(self, session_id: str, event_type: str, data: dict, turn_id: int | None = None, generation_id: int | None = None) -> dict:
        if not re.fullmatch(r"[a-z][a-z0-9._-]{0,79}", event_type) or not isinstance(data, dict):
            raise ValueError("Invalid event type or payload")
        for value in (turn_id, generation_id):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Turn and generation identifiers must be nonnegative integers")
        encoded, timestamp = _json(data), utc_now()
        clean = json.loads(encoded)
        with self._transaction() as db:
            row = db.execute("SELECT last_seq FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise KeyError("Unknown session")
            sequence = row["last_seq"] + 1
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?)", (session_id, sequence, event_type, timestamp, turn_id, generation_id, encoded))
            db.execute("UPDATE sessions SET last_seq=? WHERE id=?", (sequence, session_id))
            cost = clean.get("total_cost_usd")
            if event_type == "metrics.updated" and not clean.get("simulated") and type(cost) in {int, float} and math.isfinite(cost) and cost >= 0:
                db.execute("UPDATE sessions SET total_cost_usd=MAX(total_cost_usd,?) WHERE id=?", (cost, session_id))
        event = {
            "protocol_version": PROTOCOL_VERSION, "session_id": session_id,
            "event_seq": sequence, "event_type": event_type, "timestamp": timestamp,
            "data": clean,
        }
        if turn_id is not None:
            event["turn_id"] = turn_id
        if generation_id is not None:
            event["generation_id"] = generation_id
        return event

    def events_since(self, id: str, after: int = 0) -> list[dict]:
        if type(after) is not int or after < 0:
            raise ValueError("Event cursor must be a nonnegative integer")
        with self._lock:
            rows = self._connection.execute("SELECT * FROM events WHERE session_id=? AND event_seq>? ORDER BY event_seq", (id, after)).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["protocol_version"] = PROTOCOL_VERSION
            event["data"] = json.loads(event["data"])
            for key in ("turn_id", "generation_id"):
                if event[key] is None:
                    del event[key]
            events.append(event)
        return events

    def _create_tool(self, session_id: str, name: str, arguments: dict, idempotency_key: str, completed_result: dict | None) -> tuple[dict, bool]:
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
            raise ValueError("An idempotency key of 1–200 characters is required")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", name):
            raise ValueError("Invalid tool name")
        encoded = _json(arguments)
        result_json = _json(completed_result) if completed_result is not None else None
        with self._transaction() as db:
            existing = db.execute("SELECT * FROM tool_runs WHERE session_id=? AND idempotency_key=?", (session_id, idempotency_key)).fetchone()
            if existing:
                if existing["name"] != name or existing["arguments"] != encoded:
                    raise IdempotencyConflict("Idempotency key was already used with different tool arguments")
                return self._tool(existing), False
            row = db.execute("SELECT status FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise KeyError("Unknown session")
            if row["status"] != "active":
                raise ValueError("Cannot start a new tool in an ended session")
            tool_id, timestamp = str(uuid.uuid4()), utc_now()
            db.execute("INSERT INTO tool_runs VALUES (?,?,?,?,?,?,?,?,?,?)", (
                tool_id, session_id, name, encoded, idempotency_key,
                "succeeded" if result_json is not None else "running", result_json, None,
                timestamp, timestamp if result_json is not None else None,
            ))
            return self._tool(db.execute("SELECT * FROM tool_runs WHERE id=?", (tool_id,)).fetchone()), True

    def create_tool_run(self, session_id: str, name: str, arguments: dict, idempotency_key: str) -> tuple[dict, bool]:
        return self._create_tool(session_id, name, arguments, idempotency_key, None)

    def create_completed_tool_run(self, session_id: str, name: str, arguments: dict, idempotency_key: str, result: dict) -> tuple[dict, bool]:
        """One durable transaction for a callback, with no partial side effect."""
        return self._create_tool(session_id, name, arguments, idempotency_key, result)

    def finish_tool_run(self, id: str, result: dict | None, error: str | None = None) -> dict:
        encoded = _json(result) if result is not None else None
        safe_error = str(error)[:2000] if error is not None else None
        status = "failed" if error is not None else "succeeded"
        with self._transaction() as db:
            row = db.execute("SELECT * FROM tool_runs WHERE id=?", (id,)).fetchone()
            if row is None:
                raise KeyError("Unknown tool run")
            if row["status"] != "running":
                if row["status"] != status or row["result"] != encoded or row["error"] != safe_error:
                    raise IdempotencyConflict("Completed tool outcomes cannot be overwritten")
                return self._tool(row)
            db.execute("UPDATE tool_runs SET status=?,result=?,error=?,finished_at=? WHERE id=?", (status, encoded, safe_error, utc_now(), id))
            return self._tool(db.execute("SELECT * FROM tool_runs WHERE id=?", (id,)).fetchone())

    def tool_runs(self, session_id: str) -> list[dict]:
        with self._lock:
            return [self._tool(row) for row in self._connection.execute("SELECT * FROM tool_runs WHERE session_id=? ORDER BY started_at,rowid", (session_id,))]

    def find_tool_run(self, name: str, idempotency_key: str) -> dict | None:
        """Durable call-attempt lookup across all sessions, including old history."""
        with self._lock:
            row = self._connection.execute("SELECT * FROM tool_runs WHERE name=? AND idempotency_key=? ORDER BY started_at,rowid LIMIT 1", (name, idempotency_key)).fetchone()
            return self._tool(row) if row is not None else None

    def save_summary(self, session_id: str, summary: dict) -> None:
        with self._transaction() as db:
            changed = db.execute("UPDATE sessions SET summary=? WHERE id=?", (_json(summary), session_id)).rowcount
            if not changed:
                raise KeyError("Unknown session")

    def export_session(self, id: str) -> dict:
        # Single lock makes the export a consistent local view between events.
        with self._lock:
            session = self.get_session(id)
            if session is None:
                raise KeyError("Unknown session")
            return {"schema_version": 1, "exported_at": utc_now(), "session": session, "events": self.events_since(id), "tool_runs": self.tool_runs(id)}

    def set_review(self, session_id: str, resolved: bool) -> None:
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is None:
                raise KeyError("Unknown session")
            if resolved:
                db.execute("INSERT OR REPLACE INTO session_reviews VALUES (?,?,?)", (session_id, "resolved", utc_now()))
            else:
                db.execute("DELETE FROM session_reviews WHERE session_id=?", (session_id,))

    def conversation_overview(self, limit: int = 100) -> list[dict]:
        """Plain per-call facts derived from saved evidence; no model call is made."""
        sessions = self.list_sessions(limit)
        if not sessions:
            return []
        ids = [s["id"] for s in sessions]
        marks = ",".join("?" * len(ids))
        with self._lock:
            first_caller = {row["session_id"]: json.loads(row["data"]).get("text", "") for row in self._connection.execute(
                f"SELECT session_id,data FROM events WHERE event_type='transcript.final' AND session_id IN ({marks}) "
                "AND event_seq=(SELECT MIN(e.event_seq) FROM events e WHERE e.session_id=events.session_id AND e.event_type='transcript.final')", ids)}
            caller_turns = {row["session_id"]: row["n"] for row in self._connection.execute(
                f"SELECT session_id,COUNT(*) n FROM events WHERE event_type='transcript.final' AND session_id IN ({marks}) GROUP BY session_id", ids)}
            metrics = {row["session_id"]: json.loads(row["data"]) for row in self._connection.execute(
                f"SELECT session_id,data FROM events WHERE event_type='metrics.updated' AND session_id IN ({marks}) "
                "AND event_seq=(SELECT MAX(e.event_seq) FROM events e WHERE e.session_id=events.session_id AND e.event_type='metrics.updated')", ids)}
            tools = [self._tool(row) for row in self._connection.execute(f"SELECT * FROM tool_runs WHERE session_id IN ({marks}) ORDER BY started_at,rowid", ids)]
            reviews = {row["session_id"] for row in self._connection.execute(f"SELECT session_id FROM session_reviews WHERE session_id IN ({marks})", ids)}
        result = []
        for session in sessions:
            sid = session["id"]
            runs = [t for t in tools if t["session_id"] == sid]
            callbacks = [t for t in runs if t["name"] == "create_callback_request" and t["status"] == "succeeded"]
            unknown = []
            for run in runs:
                if run["name"] == "get_business_info" and run["status"] == "succeeded" and isinstance(run["result"], dict) \
                        and run["result"].get("known") is False:
                    topic = str(run["arguments"].get("topic", "")).strip()
                    if topic and topic not in unknown:
                        unknown.append(topic)
            summary = session.get("summary") or {}
            unresolved = [str(item) for item in summary.get("unresolved_items") or [] if not summary.get("simulated")]
            failed = sum(1 for t in runs if t["status"] == "failed")
            reasons = []
            if unknown or unresolved:
                reasons.append("unanswered")
            if failed:
                reasons.append("action_failed")
            if session["status"] == "ended" and session.get("ended_reason") in {"budget_limit", "duration_limit", "server_restart"}:
                reasons.append("cut_short")
            if session["status"] == "ended" and not caller_turns.get(sid) and not callbacks:
                reasons.append("no_conversation")
            last = metrics.get(sid, {})
            outcome = ("active" if session["status"] == "active" else "callback" if callbacks
                       else "unanswered" if "unanswered" in reasons else "problem" if failed or "cut_short" in reasons
                       else "empty" if "no_conversation" in reasons else "answered")
            config = session.get("config") or {}
            result.append({
                "session_id": sid, "created_at": session["created_at"], "ended_at": session.get("ended_at"),
                "ended_reason": session.get("ended_reason"), "status": session["status"], "transport": session["transport"],
                "mode": session["mode"], "first_question": (first_caller.get(sid) or "")[:200],
                "caller_turns": caller_turns.get(sid, 0), "callbacks": len(callbacks),
                "callback_requests": [{"name": t["result"].get("name"), "contact": t["result"].get("contact"),
                                       "reason": t["result"].get("reason"), "request_id": t["result"].get("request_id")}
                                      for t in callbacks if isinstance(t["result"], dict)],
                "unanswered": unknown + [item for item in unresolved if item not in unknown],
                "failed_actions": failed, "outcome": outcome,
                "needs_review": bool(reasons) and session["status"] == "ended" and sid not in reviews and reasons != ["no_conversation"],
                "review_reasons": reasons, "resolved": sid in reviews,
                "summary": session.get("summary"), "total_cost_usd": session["total_cost_usd"],
                "reply_ms": last.get("first_audio_ms"), "language": config.get("language"),
                "configuration_revision": config.get("configuration_revision"),
                "configuration_variant": config.get("configuration_variant", "live"),
            })
        return result

    def cost_since(self, timestamp: str) -> float:
        with self._lock:
            return float(self._connection.execute("SELECT COALESCE(SUM(total_cost_usd),0) FROM sessions WHERE created_at>=?", (timestamp,)).fetchone()[0])

    def total_cost(self) -> float:
        with self._lock:
            return float(self._connection.execute("SELECT COALESCE(SUM(total_cost_usd),0) FROM sessions").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._connection.close()
