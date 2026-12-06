"""Controlled Twilio adapter sharing the browser session engine.

No number is purchased and no call is placed at startup. Outbound calls require
an authenticated operator POST, an allowlisted E.164 number, and an explicit
request ID. Media authentication uses Twilio's signature AND a session-bound
one-use stream credential passed in TwiML parameters.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import re
import sqlite3
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from twilio.http.async_http_client import AsyncTwilioHttpClient
from twilio.request_validator import RequestValidator
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse

from .engine import BudgetError, BusyError
from .security import issue_credential, valid_origin, verify_credential


class OutboundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(pattern=r"^\+[1-9][0-9]{6,14}$")
    confirmed: StrictBool
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,100}$")


def public_url(settings, path: str, *, websocket=False):
    parts = urlsplit(settings.public_base_url)
    if parts.scheme != "https" or not parts.netloc or parts.path not in {"", "/"} or parts.query or parts.fragment or parts.username:
        raise ValueError("VOICE_PUBLIC_BASE_URL must be a public HTTPS origin")
    return ("wss" if websocket else "https") + "://" + parts.netloc + path


def validate_signature(settings, path, signature, params, *, websocket=False):
    if not settings.twilio_auth_token or not signature:
        return False
    try:
        validator = RequestValidator(settings.twilio_auth_token)
        url = public_url(settings, path, websocket=websocket)
        if validator.validate(url, params, signature):
            return True
        # HTTPS is the underlying WebSocket upgrade request. Both signed forms are
        # restricted to the same configured origin/path, never proxy-supplied hosts.
        return bool(websocket and validator.validate(public_url(settings, path), params, signature))
    except (ValueError, TypeError):
        return False


def build_twiml(settings, session_id):
    response = VoiceResponse()
    response.say("Hello. You're speaking with an AI assistant. Your audio is analyzed to help this conversation. How can I help?")
    connect = response.connect()
    stream = connect.stream(url=public_url(settings, "/telephony/media", websocket=True))
    stream.parameter(name="session_id", value=session_id)
    stream.parameter(name="credential", value=issue_credential(settings, session_id, "telephony"))
    response.hangup()
    return str(response)


class MarkLedger:
    """Twilio returns marks on clear too: those are never treated as heard audio."""
    def __init__(self):
        self.pending = {}

    def sent(self, name, generation, phrase, samples, completed):
        self.pending[name] = {"generation_id": generation, "phrase_id": phrase,
                              "samples_played": samples, "completed": completed, "cleared": False}

    def clear(self):
        for mark in self.pending.values():
            mark["cleared"] = True

    def acknowledge(self, name):
        result = self.pending.pop(name, None)
        if result is None or result.pop("cleared"):
            return None
        return result


def install_telephony(app, settings, operator, readiness):
    inbound_calls = {}
    used_streams = set()
    outbound_attempts = {}
    outbound_lock = asyncio.Lock()
    inbound_lock = asyncio.Lock()

    def enabled():
        if not settings.telephony_enabled or settings.mode != "live":
            raise HTTPException(503, "Telephony is disabled. Complete the browser runtime proof first.")
        if not all((settings.twilio_account_sid, settings.twilio_auth_token, settings.twilio_number)):
            raise HTTPException(503, "Twilio is not configured")
        if settings.phone_minute_usd is None:
            raise HTTPException(503, "Configure the estimated Voice plus Media Streams per-minute rate for this test route")
        try:
            public_url(settings, "/telephony/media")
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc

    def initial_call_budget():
        reserve = settings.phone_minute_usd + 0.05
        if reserve >= settings.max_session_cost_usd or app.state.manager.store.total_cost() + reserve >= settings.max_project_cost_usd:
            raise HTTPException(429, "Insufficient tracked-spend budget to start this call")

    async def verify_hook(request):
        if len(await request.body()) > 32768:
            raise HTTPException(413, "Webhook too large")
        params = await request.form()
        if not validate_signature(settings, request.url.path, request.headers.get("x-twilio-signature"), params):
            raise HTTPException(403, "Invalid provider signature")
        if params.get("AccountSid") != settings.twilio_account_sid:
            raise HTTPException(403, "Wrong provider account")
        return params

    @app.get("/telephony/config")
    async def config(request: Request):
        operator(request)
        return {"enabled": settings.telephony_enabled, "allowed_numbers": settings.twilio_allowed_numbers,
                "number": settings.twilio_number, "estimated_minute_usd": settings.phone_minute_usd}

    @app.post("/telephony/inbound")
    async def inbound(request: Request):
        enabled()
        params = await verify_hook(request)
        if params.get("To") != settings.twilio_number:
            raise HTTPException(403, "This route is not configured for that number")
        call_sid = params.get("CallSid", "")
        if not re.fullmatch(r"CA[0-9a-fA-F]{32}", call_sid):
            raise HTTPException(400, "Missing call identifier")
        async with inbound_lock:
            existing = inbound_calls.get(call_sid)
            if existing:
                return Response(existing, media_type="application/xml")
            previous = app.state.manager.store.find_tool_run("inbound_call", f"incoming:{call_sid}")
            if previous:
                previous_session = app.state.manager.sessions.get(previous["session_id"])
                if previous_session and not previous_session.ended:
                    twiml = build_twiml(settings, previous_session.id)
                else:
                    response = VoiceResponse()
                    response.hangup()
                    twiml = str(response)
                inbound_calls[call_sid] = twiml
                return Response(twiml, media_type="application/xml")
            health = await readiness()
            if not health["ready"]:
                response = VoiceResponse()
                response.say("The assistant is temporarily unavailable. Please try again later.")
                response.hangup()
                return Response(str(response), media_type="application/xml")
            initial_call_budget()
            try:
                session = await app.state.manager.create(transport="phone", mode="live",
                    sample_rate=health["components"]["speech"].get("output_sample_rate", 24000))
            except (BusyError, BudgetError, sqlite3.IntegrityError):
                response = VoiceResponse()
                response.reject(reason="busy")
                return Response(str(response), media_type="application/xml")
            session.phone_started = time.monotonic()
            session.emit("phone.connected", {"direction": "inbound", "call_sid": call_sid})
            session.phone_call_sid = call_sid
            app.state.manager.store.create_completed_tool_run(session.id, "inbound_call", {"call_sid": call_sid},
                f"incoming:{call_sid}", {"session_id": session.id, "call_sid": call_sid})
            twiml = build_twiml(settings, session.id)
            inbound_calls[call_sid] = twiml
            return Response(twiml, media_type="application/xml")

    @app.post("/telephony/outbound")
    async def outbound(payload: OutboundRequest, request: Request):
        operator(request)
        if request.headers.get("origin") and not valid_origin(settings, request.headers["origin"]):
            raise HTTPException(403, "Origin not allowed")
        enabled()
        if payload.confirmed is not True or payload.to not in settings.twilio_allowed_numbers:
            raise HTTPException(403, "Explicit confirmation and an allowlisted test number are required")
        async with outbound_lock:
            # Recover durable prior attempts as well as same-process retries. No automatic
            # retry after an ambiguous provider response: that could place a second call.
            prior = outbound_attempts.get(payload.request_id)
            if prior:
                if prior["to"] != payload.to:
                    raise HTTPException(409, "Request ID was already used for another number")
                return {**prior, "credential": issue_credential(settings, prior["session_id"])}
            run = app.state.manager.store.find_tool_run("outbound_call", f"dial:{payload.request_id}")
            if run:
                if run["arguments"].get("to") != payload.to:
                    raise HTTPException(409, "Request ID was already used for another number")
                if run.get("result"):
                    return {**run["result"], "credential": issue_credential(settings, run["session_id"])}
                raise HTTPException(409, "This call attempt already exists. Check its provider status before placing another call.")
            health = await readiness()
            if not health["ready"]:
                raise HTTPException(503, health["reason"])
            initial_call_budget()
            try:
                session = await app.state.manager.create(transport="phone", mode="live",
                    sample_rate=health["components"]["speech"].get("output_sample_rate", 24000))
            except (BusyError, BudgetError, sqlite3.IntegrityError) as exc:
                raise HTTPException(409, "Another session is active or the spending limit has been reached") from exc
            row, _ = app.state.manager.store.create_tool_run(session.id, "outbound_call", {"to": payload.to}, f"dial:{payload.request_id}")
            result = {"session_id": session.id, "to": payload.to, "status": "submitting", "request_id": payload.request_id}
            outbound_attempts[payload.request_id] = result
            http = AsyncTwilioHttpClient(timeout=12)
            client = Client(settings.twilio_account_sid, settings.twilio_auth_token, http_client=http)
            try:
                call = await client.calls.create_async(to=payload.to, from_=settings.twilio_number,
                    twiml=build_twiml(settings, session.id), timeout=30, time_limit=settings.max_session_seconds,
                    status_callback=public_url(settings, f"/telephony/status/{session.id}"),
                    status_callback_event=["initiated", "ringing", "answered", "completed"], status_callback_method="POST")
                session.phone_call_sid = call.sid
                result.update(status=call.status, call_sid=call.sid)
                app.state.manager.store.finish_tool_run(row["id"], result)
                session.emit("phone.dialing", {"call_sid": call.sid, "to": payload.to})
                return {**result, "credential": issue_credential(settings, session.id)}
            except Exception as exc:
                result["status"] = "outcome_unknown"
                app.state.manager.store.finish_tool_run(row["id"], result, error="Provider call outcome is unknown; do not retry automatically")
                await session.stop("outbound_outcome_unknown")
                raise HTTPException(502, "The provider response was not confirmed. Check Twilio for this attempt before dialing again.") from exc
            finally:
                with contextlib.suppress(Exception):
                    await http.close()

    @app.post("/telephony/status/{session_id}")
    async def status(session_id: str, request: Request):
        params = await verify_hook(request)
        session = app.state.manager.sessions.get(session_id)
        if session:
            call_sid = params.get("CallSid", "")
            if not re.fullmatch(r"CA[0-9a-fA-F]{32}", call_sid):
                raise HTTPException(403, "Invalid call identifier")
            expected = getattr(session, "phone_call_sid", None)
            if expected is None:
                # A signed status may race the create-call response. Bind it only
                # to the exact number pair recorded before that provider request.
                attempt = next((r for r in app.state.manager.store.tool_runs(session.id) if r["name"] == "outbound_call"), None)
                if not attempt or params.get("To") != attempt["arguments"].get("to") or params.get("From") != settings.twilio_number:
                    raise HTTPException(403, "Status does not match this call attempt")
                session.phone_call_sid = call_sid
            elif expected != call_sid:
                raise HTTPException(403, "Status does not match this call")
            call_status = params.get("CallStatus")
            session.emit("phone.status", {"status": call_status, "call_sid": params.get("CallSid")})
            if call_status == "in-progress" and session.phone_started is None:
                session.phone_started = time.monotonic()
            if call_status in {"completed", "failed", "busy", "no-answer", "canceled"}:
                await session.stop(f"phone_{call_status}")
        return Response(status_code=204)

    @app.websocket("/telephony/media")
    async def media(websocket: WebSocket):
        if not settings.telephony_enabled or not validate_signature(settings, "/telephony/media", websocket.headers.get("x-twilio-signature"), {}, websocket=True):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        session = None
        sender = receiver = None
        clear = None

        async def receive_object(timeout=None):
            raw = await asyncio.wait_for(websocket.receive_text(), timeout) if timeout else await websocket.receive_text()
            if len(raw) > 16384:
                raise ValueError("Provider message too large")
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Provider message must be an object")
            return value, raw

        try:
            first, _ = await receive_object(5)
            if first.get("event") == "connected":
                start, _ = await receive_object(5)
            else:
                start = first
            info = start.get("start", {})
            parameters = info.get("customParameters", {})
            session_id, credential = parameters.get("session_id", ""), parameters.get("credential", "")
            if not isinstance(session_id, str) or not isinstance(credential, str):
                raise ValueError("Invalid stream credentials")
            candidate = app.state.manager.sessions.get(session_id)
            if (start.get("event") != "start" or not candidate or candidate.ended or candidate.transport != "phone"
                or candidate.audio_connected or info.get("accountSid") != settings.twilio_account_sid
                or info.get("callSid") != getattr(candidate, "phone_call_sid", None)
                or not verify_credential(settings, credential, session_id, "telephony")
                or credential in used_streams):
                await websocket.close(code=4403)
                return
            format_ = info.get("mediaFormat", {})
            if format_.get("encoding") != "audio/x-mulaw" or format_.get("sampleRate") != 8000 or format_.get("channels") != 1:
                await websocket.close(code=4400)
                return
            stream_sid = info.get("streamSid", start.get("streamSid"))
            if not isinstance(stream_sid, str) or not re.fullmatch(r"MZ[0-9a-fA-F]{32}", stream_sid):
                await websocket.close(code=4400)
                return
            # Only a fully authenticated stream may mutate or stop this session.
            session = candidate
            used_streams.add(credential)
            session.audio_connected = True
            from pipecat.frames.frames import OutputAudioRawFrame, InterruptionFrame
            from pipecat.serializers.twilio import TwilioFrameSerializer
            from .pipeline import AudioPipeline
            serializer = TwilioFrameSerializer(stream_sid=stream_sid, params=TwilioFrameSerializer.InputParams(auto_hang_up=False))
            await serializer.setup(SimpleNamespace(audio_in_sample_rate=16000))
            pipeline = AudioPipeline(session)
            session.pipeline = pipeline
            await pipeline.start()
            session.capture_enabled = True
            session.phone_started = session.phone_started or time.monotonic()
            marks = MarkLedger()
            output_lock = asyncio.Lock()

            async def clear(generation):
                async with output_lock:
                    marks.clear()
                    payload = await serializer.serialize(InterruptionFrame())
                    if payload:
                        await asyncio.wait_for(websocket.send_text(payload), 1)

            session.clear_hooks.append(clear)

            async def send():
                deadline = time.monotonic()
                while not session.ended:
                    try:
                        packet = await asyncio.wait_for(session.audio_queue.get(), .5)
                    except asyncio.TimeoutError:
                        deadline = time.monotonic()
                        continue
                    if packet.generation != session.generation:
                        continue
                    await asyncio.sleep(max(0, min(.02, deadline - time.monotonic())))
                    async with output_lock:
                        if packet.generation != session.generation:
                            continue
                        message = await serializer.serialize(OutputAudioRawFrame(packet.pcm, packet.sample_rate, 1))
                        if message:
                            await asyncio.wait_for(websocket.send_text(message), 1)
                        phrase = session.phrases.get((packet.generation, packet.phrase))
                        end = packet.sample_offset + len(packet.pcm) // 2
                        if phrase:
                            phrase.sent_samples = end
                        if packet.sequence == 0 or packet.flags & 1:
                            name = f"g{packet.generation}-p{packet.phrase}-s{end}"
                            if len(marks.pending) >= 512:
                                raise ValueError("Playback acknowledgements are not arriving")
                            marks.sent(name, packet.generation, packet.phrase, end, bool(packet.flags & 1))
                            await asyncio.wait_for(websocket.send_json({"event": "mark", "streamSid": stream_sid, "mark": {"name": name}}), 1)
                    deadline = max(deadline, time.monotonic()) + len(packet.pcm) / (2 * packet.sample_rate)

            async def receive():
                previous_sequence = -1
                input_start, input_samples = time.monotonic(), 0
                while not session.ended:
                    event, raw = await receive_object()
                    sequence = event.get("sequenceNumber")
                    if type(sequence) not in {int, str} or not re.fullmatch(r"[0-9]{1,12}", str(sequence)):
                        raise ValueError("Invalid provider sequence")
                    sequence = int(sequence)
                    if sequence <= previous_sequence or event.get("streamSid") != stream_sid:
                        raise ValueError("Invalid provider stream sequence")
                    previous_sequence = sequence
                    if event.get("event") == "media":
                        media_data = event.get("media", {})
                        if media_data.get("track") != "inbound":
                            raise ValueError("Only inbound caller audio is accepted")
                        encoded = media_data.get("payload", "")
                        if not isinstance(encoded, str):
                            raise ValueError("Invalid caller audio payload")
                        pcmu = base64.b64decode(encoded, validate=True)
                        if not 1 <= len(pcmu) <= 1600:
                            raise ValueError("Provider audio packet exceeds 200 ms")
                        input_samples += len(pcmu)
                        if input_samples > (time.monotonic() - input_start + 1) * 8000 * 1.25:
                            raise ValueError("Provider audio is arriving faster than real time")
                        frame = await serializer.deserialize(raw)
                        if frame and not session.paused and not session.muted:
                            await pipeline.feed(frame)
                    elif event.get("event") == "mark":
                        progress = marks.acknowledge(event.get("mark", {}).get("name"))
                        if progress:
                            await session.playback_progress(progress)
                    elif event.get("event") == "stop":
                        return

            sender, receiver = asyncio.create_task(send()), asyncio.create_task(receive())
            done, _ = await asyncio.wait([sender, receiver], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, ValueError, TypeError, KeyError, AttributeError, asyncio.TimeoutError, RuntimeError):
            pass
        finally:
            for task in (sender, receiver):
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
            if session:
                if clear in session.clear_hooks:
                    session.clear_hooks.remove(clear)
                session.audio_connected = False
                await session.stop("phone_disconnected")
            with contextlib.suppress(RuntimeError):
                await websocket.close(code=1000)
