"""Authenticated FastAPI control plane and two bounded WebSocket channels."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import ipaddress
import json
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .config import ROOT, Settings
from .agent_configuration import AgentConfiguration
from .decisions import DecisionService
from .documents import MAX_UPLOAD_BYTES, DocumentError, extract_text
from .engine import BudgetError, BusyError, SessionManager
from .protocol import MAX_PACKET_BYTES, PROTOCOL_VERSION, pack_audio
from .security import issue_credential, valid_origin, verify_credential, verify_operator
from .speech import SpeechClient
from .store import Store


class Login(BaseModel):
    token: str = Field(min_length=1, max_length=4096)


class NewSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transport: Literal["browser"] = "browser"
    mode: Literal["demo", "live"] | None = None
    voice_provider: Literal["pipeline", "gpt_live"] | None = None
    voice_model: Literal["gpt-live-1.1", "gpt-live-1"] | None = None
    configuration: Literal["live", "draft"] = "live"
    # A Voice lab test may try another language without changing saved settings.
    language: Literal["fa", "en"] | None = None


class RevisionAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resolved: StrictBool


class LiveOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sdp: str = Field(min_length=4, max_length=48000)


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_type: Literal["control.interrupt", "control.stop", "control.mute", "control.resume", "playback.progress", "playback.cleared", "playback.stats", "demo.message", "live.output.blocked.ack"]
    data: dict = Field(default_factory=dict)


class PlaybackProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: StrictInt = Field(ge=0, le=0xFFFFFFFF)
    phrase_id: StrictInt = Field(ge=1, le=0xFFFFFFFF)
    samples_played: StrictInt = Field(ge=0, le=0xFFFFFFFF)
    completed: StrictBool = False
    client_time_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class PlaybackCleared(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: StrictInt = Field(ge=0, le=0xFFFFFFFF)
    client_time_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class PlaybackStats(BaseModel):
    model_config = ConfigDict(extra="forbid")
    generation_id: StrictInt = Field(ge=0, le=0xFFFFFFFF)
    underrun_events: StrictInt = Field(ge=0, le=1_000_000)
    underrun_frames: StrictInt = Field(ge=0, le=0xFFFFFFFF)
    sample_rate: StrictInt = Field(ge=8000, le=192000)


def next_audio_deadline(previous: float, now: float, duration: float) -> float:
    # Keep the sample timeline through small scheduling delays. Bound catch-up
    # after a provider stall to the browser's 120-ms startup buffer.
    return max(previous, now - 0.12) + duration


def _loopback(request: Request):
    try:
        return bool(request.client and ipaddress.ip_address(request.client.host).is_loopback)
    except ValueError:
        return False


def create_app(settings: Settings | None = None, *, manager=None):
    settings = settings or Settings()
    login_attempts = defaultdict(deque)

    @asynccontextmanager
    async def lifespan(app):
        if app.state.manager is None:
            store = Store(settings.database_path)
            if settings.speech_provider == "qwen":
                from .qwen_speech import QwenSpeechClient
                speech = QwenSpeechClient(settings)
            else:
                speech = SpeechClient(settings)
            app.state.manager = SessionManager(settings, store, speech, DecisionService(settings))
        yield
        await app.state.manager.close()
        app.state.manager.store.close()

    app = FastAPI(title="Cadence voice-agent API", version="0.1.0", lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None)
    app.state.settings = settings
    app.state.manager = manager

    @app.middleware("http")
    async def guard(request, call_next):
        length = request.headers.get("content-length", "0")
        limit = MAX_UPLOAD_BYTES + 1024 if request.url.path == "/knowledge/extract" else 65536
        try:
            if int(length) > limit:
                return JSONResponse({"detail": "Request too large"}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
        # Browser writes require exact Origin; a command-line operator may use a bearer token.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not request.url.path.startswith("/telephony/"):
            origin = request.headers.get("origin")
            if origin is not None and not valid_origin(settings, origin):
                return JSONResponse({"detail": "Origin is not allowed"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "microphone=(self), camera=()"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:; img-src 'self' data:; font-src 'self'; worker-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
        if request.url.path.startswith(("/sessions", "/auth", "/configuration", "/conversations", "/usage", "/knowledge")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def operator(request):
        bearer = request.headers.get("authorization", "")
        if bearer.startswith("Bearer ") and verify_operator(settings, bearer[7:]):
            return
        if verify_credential(settings, request.cookies.get("cadence_operator", ""), "operator", "operator"):
            return
        raise HTTPException(401, "Sign in with the configured operator token")

    def set_cookie(response, request):
        credential = issue_credential(settings, "operator", "operator")
        response.set_cookie("cadence_operator", credential, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https" or settings.public_base_url.startswith("https://"),
                            max_age=settings.credential_ttl_seconds, path="/")

    @app.post("/auth/login")
    async def login(payload: Login, request: Request, response: Response):
        host = request.client.host if request.client else "unknown"
        now = time.monotonic()
        attempts = login_attempts[host]
        while attempts and now - attempts[0] > 60:
            attempts.popleft()
        if len(attempts) >= 10:
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.")
        attempts.append(now)
        if not verify_operator(settings, payload.token):
            raise HTTPException(401, "Invalid operator token")
        attempts.clear()
        set_cookie(response, request)
        return {"authenticated": True}

    @app.post("/auth/demo")
    async def demo_login(request: Request, response: Response):
        if settings.mode != "demo" or not _loopback(request):
            raise HTTPException(403, "Automatic sample access is available only from this machine")
        set_cookie(response, request)
        return {"authenticated": True, "mode": "demo"}

    @app.get("/auth/status")
    async def auth_status(request: Request):
        try:
            operator(request)
            return {"authenticated": True}
        except HTTPException:
            return {"authenticated": False}

    @app.post("/auth/logout")
    async def logout(response: Response):
        response.delete_cookie("cadence_operator", path="/")
        return {"authenticated": False}

    async def readiness(voice_provider=None, language=None):
        components = {"conversation": {"configured": settings.conversation_configured, "access_verified": False,
                                       "provider": settings.conversation_provider,
                                       "region": "eu-central-1" if settings.conversation_provider == "qwen" else "provider_default"},
                      "speech": {"ready": False}, "decisions": {"configured": False, "access_verified": False}}
        if settings.mode == "demo":
            return {"mode": "demo", "ready": True, "components": components,
                    "reason": "Deterministic text simulation. Live speech needs a configured GPU worker and provider key."}
        if (voice_provider or settings.voice_provider) == "gpt_live":
            ready = bool(settings.openai_api_key and settings.operator_token and settings.conversation_configured
                         and settings.speech_provider == "qwen" and settings.qwen_speech_configured)
            components["speech"] = {"ready": ready, "provider": "gpt_live", "model": settings.live_model,
                                    "access_verified": False, "output_sample_rate": 24000}
            components["decisions"] = {"configured": True, "input_kind": "native_live_conversation", "access_verified": False}
            return {"mode": "live", "ready": ready, "components": components,
                "reason": "GPT-Live configured; project access requires a real connection." if ready else
                    "Configure VOICE_OPENAI_API_KEY, the business conversation provider, and Qwen speech for verified callback readbacks."}
        if settings.speech_provider == "qwen":
            if (language or settings.language) == "fa":
                return {"mode": "live", "ready": False, "components": components,
                    "reason": "Use GPT-Live for Farsi. Persian streaming recognition is not documented for the configured Qwen comparison model; VOICE_LANGUAGE=en retains the English comparison."}
            components["speech"] = await app.state.manager.speech.health()
            components["decisions"] = {"configured": settings.qwen_speech_configured,
                                       "access_verified": False, "input_kind": "transcript",
                                       "model": settings.qwen_decision_model, "region": "ap-southeast-1"}
            ready = bool(settings.conversation_configured and settings.operator_token and components["speech"].get("ready"))
            return {"mode": "live", "ready": ready, "components": components,
                    "reason": "Frankfurt conversation and Singapore speech configured. Provider access is verified by actual turns, not configuration readiness." if ready else "Configure Frankfurt conversation, Singapore speech credentials and operator access."}
        if settings.conversation_provider == "qwen":
            components["speech"] = {"ready": False, "provider": "qwen", "region": "eu-central-1",
                                    "reason": "EU streaming ASR/TTS availability and integration are not verified"}
            components["decisions"] = {"configured": False, "access_verified": False,
                                       "reason": "Native audio decisions are unavailable on the EU path"}
            return {"mode": "live", "ready": False, "components": components,
                    "reason": "Qwen Frankfurt conversation is configured separately. EU streaming speech is not enabled; no non-EU fallback is allowed. Run tools/qwen_eu_check.py to check workspace model availability."}
        if settings.speech_worker_token:
            try:
                worker = await app.state.manager.speech.health()
                components["speech"] = worker
                if settings.conversation_provider != "qwen":
                    components["decisions"] = worker.get("decisions", components["decisions"])
            except Exception:
                components["speech"] = {"ready": False, "reason": "Speech worker is unavailable or not warmed"}
        ready = bool(settings.conversation_configured and settings.speech_worker_token and settings.operator_token and components["speech"].get("ready"))
        return {"mode": settings.mode, "ready": ready, "components": components,
                "reason": "Configured services are reachable; provider access and live speech still need verification." if ready else "Configure operator access, the selected conversation provider, and the speech worker. Qwen needs a Frankfurt key/workspace and confirmed EU inference scope."}

    @app.get("/health/ready")
    async def health():
        pipeline, live = await readiness("pipeline"), await readiness("gpt_live")
        # The Qwen comparison is English-only; report whether it can run an English test.
        english = await readiness("pipeline", "en") if settings.speech_provider == "qwen" else pipeline
        pipeline_languages = ["en"] if settings.speech_provider == "qwen" else ["en", "fa"]
        selected = live if settings.voice_provider == "gpt_live" else pipeline
        return {**selected, "language": settings.language, "default_voice_provider": settings.voice_provider,
                "voice_profiles": [
                    {"id": "gpt_live", "label": "GPT-Live", "ready": live["ready"], "reason": live["reason"],
                     "models": ["gpt-live-1.1", "gpt-live-1"], "default_model": settings.live_model, "languages": ["fa", "en"]},
                    {"id": "pipeline", "label": "Qwen pipeline" if settings.speech_provider == "qwen" else "Legacy speech pipeline",
                     "ready": english["ready"] if settings.mode == "live" else pipeline["ready"], "reason": english["reason"] if settings.mode == "live" else pipeline["reason"],
                     "models": [], "default_model": "", "languages": pipeline_languages}]}

    def get_session(session_id):
        session = app.state.manager.sessions.get(session_id)
        if session is None:
            raise HTTPException(404, "Active session not found")
        return session

    @app.get("/configuration")
    async def get_configuration(request: Request):
        operator(request)
        return app.state.manager.configuration_view()

    @app.post("/configuration")
    async def update_configuration(payload: AgentConfiguration, request: Request):
        operator(request)
        try:
            return await app.state.manager.update_configuration(payload)
        except (BusyError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/configuration/draft")
    async def save_draft(payload: AgentConfiguration, request: Request):
        operator(request)
        try:
            return await app.state.manager.save_draft(payload)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/configuration/draft/discard")
    async def discard_draft(request: Request):
        operator(request)
        return await app.state.manager.discard_draft()

    @app.post("/configuration/publish")
    async def publish(payload: RevisionAction, request: Request):
        operator(request)
        try:
            return await app.state.manager.publish(payload.revision)
        except (BusyError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/configuration/restore")
    async def restore(payload: RevisionAction, request: Request):
        operator(request)
        try:
            return await app.state.manager.restore_previous(payload.revision)
        except (BusyError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/knowledge/extract")
    async def extract(request: Request):
        operator(request)
        from urllib.parse import unquote
        name = unquote(request.headers.get("x-filename", ""))[:255]
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "Files can be at most 5 MB.")
        try:
            return await asyncio.to_thread(extract_text, name, bytes(body))
        except DocumentError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/conversations")
    async def conversations(request: Request):
        operator(request)
        return app.state.manager.conversations()

    @app.post("/conversations/{session_id}/review")
    async def review(session_id: str, payload: Review, request: Request):
        operator(request)
        try:
            app.state.manager.store.set_review(session_id, payload.resolved)
        except KeyError as exc:
            raise HTTPException(404, "Conversation not found") from exc
        return {"resolved": payload.resolved}

    @app.get("/usage")
    async def usage(request: Request):
        operator(request)
        return app.state.manager.usage()

    @app.get("/sessions")
    async def list_sessions(request: Request):
        operator(request)
        return {"sessions": app.state.manager.store.list_sessions()}

    @app.post("/sessions", status_code=201)
    async def create_session(payload: NewSession, request: Request):
        operator(request)
        mode = payload.mode or settings.mode
        rate = 24000
        if mode == "live":
            if settings.mode != "live":
                raise HTTPException(409, "This server is configured for sample sessions. Configure live mode first.")
            selected = payload.voice_provider or settings.voice_provider
            if payload.language == "fa" and selected == "pipeline" and settings.speech_provider == "qwen":
                raise HTTPException(409, "Farsi needs the GPT-Live voice engine. Choose GPT-Live or English.")
            state = await readiness(payload.voice_provider, payload.language)
            if not state["ready"]:
                raise HTTPException(503, state["reason"])
            rate = state["components"]["speech"].get("output_sample_rate", 24000)
        try:
            session = await app.state.manager.create(mode=mode, sample_rate=rate,
                voice_provider=payload.voice_provider, voice_model=payload.voice_model, variant=payload.configuration,
                language=payload.language)
        except (BusyError, sqlite3.IntegrityError) as exc:
            raise HTTPException(409, "A conversation is already active. Stop it before starting another.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except BudgetError as exc:
            raise HTTPException(429, str(exc)) from exc
        return {"session_id": session.id, "credential": issue_credential(settings, session.id),
                "protocol_version": PROTOCOL_VERSION, "mode": mode, "output_sample_rate": rate,
                "status": session.state, "config": app.state.manager.store.get_session(session.id)["config"]}

    @app.post("/sessions/{session_id}/live")
    async def connect_live(session_id: str, payload: LiveOffer, request: Request):
        operator(request)
        session = get_session(session_id)
        if session.ended or session.voice_provider != "gpt_live" or session.mode != "live":
            raise HTTPException(409, "This session does not use GPT-Live")
        if session.live_connection and session.live_connection.closed.is_set():
            await session.live_connection.close()
            session.live_connection = None
        if session.live_connection or getattr(session, "live_starting", False):
            raise HTTPException(409, "GPT-Live is already connected")
        from .gpt_live import LiveConnection, LiveGateway, LiveProviderError
        session.live_starting = True
        connection = None
        try:
            business = app.state.manager.business
            native = await LiveGateway(settings).create(payload.sdp, session.voice_model, business_context={
                "business": business.info["name"], "description": business.info.get("description", ""),
                "sample_data": business.info.get("sample_data", False),
                "available_topics": [key for key in business.info if key not in {"sample_data", "schema_version"}]})
            connection = LiveConnection(session, native["session_id"])
            await connection.attach()
            if session.ended:
                await connection.close()
                raise HTTPException(409, "Session ended during connection")
            session.live_connection = connection
            session.emit("live.connected", {"provider": "openai", "model": session.voice_model,
                "playback_verified": False, "transport": "webrtc"})
            return {"sdp": native["sdp"], "model": session.voice_model}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except LiveProviderError as exc:
            if connection:
                await connection.close()
            raise HTTPException(502, str(exc)) from None
        except (OSError, TimeoutError):
            if connection:
                await connection.close()
            raise HTTPException(502, "GPT-Live connection failed. Check project access, billing and network; no automatic retry was made.") from None
        except HTTPException:
            raise
        except Exception:
            if connection:
                await connection.close()
            raise HTTPException(502, "GPT-Live server connection failed. No automatic retry was made.") from None
        finally:
            session.live_starting = False

    @app.get("/sessions/{session_id}")
    async def read_session(session_id: str, request: Request):
        operator(request)
        record = app.state.manager.store.get_session(session_id)
        if not record:
            raise HTTPException(404, "Session not found")
        live = app.state.manager.sessions.get(session_id)
        if live:
            record.update(state=live.state, metrics=live.metrics, generation_id=live.generation, muted=live.muted)
        return record

    @app.post("/sessions/{session_id}/credential")
    async def renew_credential(session_id: str, request: Request):
        operator(request)
        if not app.state.manager.store.get_session(session_id):
            raise HTTPException(404, "Session not found")
        return {"credential": issue_credential(settings, session_id)}

    @app.post("/sessions/{session_id}/stop")
    async def stop_session(session_id: str, request: Request):
        operator(request)
        session = app.state.manager.sessions.get(session_id)
        if session:
            await session.stop()
        elif not app.state.manager.store.get_session(session_id):
            raise HTTPException(404, "Session not found")
        return {"status": "ended"}

    @app.post("/sessions/{session_id}/summary")
    async def summary(session_id: str, request: Request):
        operator(request)
        try:
            return {"summary": await app.state.manager.summary(session_id)}
        except KeyError as exc:
            raise HTTPException(404, "Session not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except BudgetError as exc:
            raise HTTPException(429, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "The summary provider is unavailable. Your session evidence is saved.") from exc

    @app.get("/sessions/{session_id}/export")
    async def export(session_id: str, request: Request):
        operator(request)
        if not app.state.manager.store.get_session(session_id):
            raise HTTPException(404, "Session not found")
        data = app.state.manager.store.export_session(session_id)
        data["versions"] = {name: importlib.metadata.version(name) for name in ("fastapi", "pydantic-ai-slim", "pipecat-ai", "google-genai")}
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="cadence-{session_id}.json"'})

    async def authenticate_ws(websocket, session_id):
        offers = [s.strip() for s in websocket.headers.get("sec-websocket-protocol", "").split(",")]
        tokens = [s[len("credential."):] for s in offers if s.startswith("credential.")]
        if ("cadence.v1" not in offers or len(tokens) != 1 or not valid_origin(settings, websocket.headers.get("origin"))
            or not verify_credential(settings, tokens[0], session_id)):
            await websocket.close(code=4401)
            return None
        session = app.state.manager.sessions.get(session_id)
        if session is None:
            await websocket.close(code=4404)
            return None
        await websocket.accept(subprotocol="cadence.v1")
        return session, tokens[0]

    @app.websocket("/ws/sessions/{session_id}/events")
    async def events_ws(websocket: WebSocket, session_id: str):
        auth = await authenticate_ws(websocket, session_id)
        if not auth:
            return
        session, credential = auth
        try:
            after = int(websocket.query_params.get("after", "0"))
            if after < 0:
                raise ValueError
        except ValueError:
            await websocket.close(code=4400)
            return
        if len(session.subscribers) >= 3:
            await websocket.close(code=4429)
            return
        queue = asyncio.Queue(maxsize=256)
        session.subscribers.add(queue)
        # Subscribe before the snapshot; sequence filtering removes duplicate live deliveries.
        replay = app.state.manager.store.events_since(session_id, after)

        async def send():
            sequence = after
            for event in replay:
                await websocket.send_json(event)
                sequence = event["event_seq"]
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    if not verify_credential(settings, credential, session_id):
                        await websocket.close(code=4401)
                        return
                    continue
                if event is None:
                    await websocket.close(code=1013)
                    return
                if event["event_seq"] > sequence:
                    await websocket.send_json(event)
                    sequence = event["event_seq"]

        async def receive():
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                raw = message.get("text")
                if not isinstance(raw, str):
                    await websocket.close(code=1003)
                    return
                if len(raw) > 8192:
                    await websocket.close(code=1009)
                    return
                if not verify_credential(settings, credential, session_id):
                    await websocket.close(code=4401)
                    return
                try:
                    control = Control.model_validate_json(raw)
                    kind, data = control.event_type, control.data
                    if kind == "control.interrupt":
                        if session.voice_provider == "gpt_live":
                            await session.interrupt(pause=True)
                            if session.live_connection:
                                await session.live_connection.close()
                                session.live_connection = None
                        else:
                            await session.interrupt()
                    elif kind == "control.stop":
                        await session.stop()
                    elif kind == "control.resume":
                        await session.resume()
                    elif kind == "control.mute":
                        if type(data.get("muted")) is not bool:
                            raise ValueError("muted must be a boolean")
                        session.muted = data["muted"]
                        session.capture_epoch += 1
                        if session.muted:
                            await session.interrupt("muted")
                        if session.pipeline:
                            await session.pipeline.reset_capture()
                        if session.live_connection:
                            await session.live_connection.send("session.input_audio.mute" if session.muted else "session.input_audio.unmute")
                        session.emit("session.state", {"status": session.state, "muted": session.muted})
                    elif kind == "playback.progress":
                        await session.playback_progress(PlaybackProgress.model_validate(data).model_dump())
                    elif kind == "playback.cleared":
                        session.playback_cleared(PlaybackCleared.model_validate(data).model_dump())
                    elif kind == "playback.stats":
                        session.playback_stats(PlaybackStats.model_validate(data).model_dump())
                    elif kind == "live.output.blocked.ack":
                        live = session.live_connection
                        if live and live.readback_token and data.get("token") == live.readback_token:
                            live.output_blocked.set()
                    elif kind == "demo.message":
                        text = data.get("text")
                        if session.mode != "demo" or not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
                            raise ValueError("A sample message must be 1–4000 characters in a sample session")
                        await session.start_turn(text=text)
                except BudgetError:
                    await session.stop("budget_limit")
                except (ValueError, TypeError):
                    session.emit("error", {"code": "invalid_control", "message": "The control message was invalid.", "recoverable": True})

        sender, receiver = asyncio.create_task(send()), asyncio.create_task(receive())
        try:
            await asyncio.wait([sender, receiver], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (sender, receiver):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                    await task
            session.subscribers.discard(queue)
            if not session.ended and not session.subscribers:
                await session.interrupt("event_connection_lost", pause=True)

    @app.websocket("/ws/sessions/{session_id}/audio")
    async def audio_ws(websocket: WebSocket, session_id: str):
        auth = await authenticate_ws(websocket, session_id)
        if not auth:
            return
        session, credential = auth
        if session.ended or session.mode != "live" or session.transport != "browser" or session.audio_connected:
            await websocket.close(code=4409)
            return
        from .pipeline import AudioPipeline
        from pipecat.frames.frames import OutputAudioRawFrame
        session.audio_connected = True
        if session.voice_provider == "gpt_live":
            from .gpt_live import LiveOutputPipeline
            pipeline = LiveOutputPipeline(session)
        else:
            pipeline = AudioPipeline(session)
        session.pipeline = pipeline
        try:
            await pipeline.start()
        except Exception:
            session.audio_connected = False
            session.pipeline = None
            with contextlib.suppress(Exception):
                await pipeline.close()
            session.emit("error", {"code": "audio_unavailable", "message": "The audio pipeline could not start.", "recoverable": True})
            await websocket.close(code=1011)
            return

        async def receive():
            sequence = None
            offset = None
            previous_enabled = False
            capture_epoch = session.capture_epoch
            input_start, input_samples = time.monotonic(), 0
            while not session.ended:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                raw = message.get("bytes")
                if not isinstance(raw, bytes):
                    raise ValueError("Audio requires binary frames")
                if len(raw) > MAX_PACKET_BYTES:
                    raise ValueError("Oversized audio packet")
                if not verify_credential(settings, credential, session_id):
                    await websocket.close(code=4401)
                    return
                frame = await pipeline.serializer.deserialize(raw)
                packet = frame.metadata["packet"]
                if not session.capture_enabled or session.paused or session.muted:
                    previous_enabled = False
                    continue
                if not previous_enabled or capture_epoch != session.capture_epoch:
                    sequence, offset = None, None
                    input_start, input_samples = time.monotonic(), 0
                    capture_epoch = session.capture_epoch
                previous_enabled = True
                if sequence is not None and (packet.sequence != sequence + 1 or packet.sample_offset != offset):
                    raise ValueError("Audio packet sequence is discontinuous")
                sequence, offset = packet.sequence, packet.sample_offset + len(packet.pcm) // 2
                input_samples += len(packet.pcm) // 2
                if input_samples > (time.monotonic() - input_start + 1) * 16000 * 1.25:
                    raise ValueError("Audio input is arriving faster than real time")
                # Capture is continuous during a reply; old input generation may briefly lag
                # its control event. Input sequence is authoritative; output generation gates playback.
                if packet.generation > session.generation:
                    raise ValueError("Future audio generation")
                await pipeline.feed(frame)

        async def send():
            deadline = time.monotonic()
            while not session.ended:
                try:
                    packet = await asyncio.wait_for(session.audio_queue.get(), 0.5)
                except asyncio.TimeoutError:
                    deadline = time.monotonic()
                    continue
                if packet.generation != session.generation:
                    continue
                delay = deadline - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(min(delay, .02))
                if packet.generation != session.generation:
                    continue
                frame = OutputAudioRawFrame(packet.pcm, packet.sample_rate, 1)
                frame.metadata["packet"] = packet
                await asyncio.wait_for(websocket.send_bytes(await pipeline.serializer.serialize(frame)), 1)
                phrase = session.phrases.get((packet.generation, packet.phrase))
                if phrase:
                    phrase.sent_samples = packet.sample_offset + len(packet.pcm) // 2
                deadline = next_audio_deadline(deadline, time.monotonic(), len(packet.pcm) / (2 * packet.sample_rate))
            await websocket.close(code=1000)

        sender, receiver = asyncio.create_task(send()), asyncio.create_task(receive())
        try:
            done, _ = await asyncio.wait([sender, receiver], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                try:
                    task.result()
                except (ValueError, asyncio.TimeoutError, RuntimeError):
                    session.emit("error", {"code": "audio_protocol", "message": "Audio input was invalid or the connection stalled. Resume the microphone to try again.", "recoverable": True})
        except WebSocketDisconnect:
            pass
        finally:
            for task in (sender, receiver):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError, ValueError, asyncio.TimeoutError):
                    await task
            session.audio_connected = False
            if not session.ended:
                await session.interrupt("audio_connection_lost", pause=True)
            with contextlib.suppress(RuntimeError, asyncio.TimeoutError):
                await pipeline.close()
            if session.pipeline is pipeline:
                session.pipeline = None
            with contextlib.suppress(RuntimeError):
                await websocket.close(code=1000)

    # Twilio is registered lazily so browser/demo work does not require configured telephony.
    from .telephony import install_telephony
    install_telephony(app, settings, operator, lambda: readiness("pipeline"))

    dashboard = ROOT / "apps" / "dashboard" / "dist"
    if dashboard.is_dir():
        app.mount("/assets", StaticFiles(directory=dashboard / "assets"), name="assets")
        @app.get("/{path:path}", include_in_schema=False)
        async def frontend(path: str):
            candidate = (dashboard / path).resolve()
            if candidate.is_relative_to(dashboard.resolve()) and candidate.is_file():
                return FileResponse(candidate)
            if path.startswith(("ws/", "api/", "telephony/")):
                raise HTTPException(404)
            return FileResponse(dashboard / "index.html")

    return app


app = create_app()
