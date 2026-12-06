from __future__ import annotations

import base64
import binascii
from contextlib import asynccontextmanager
import hmac
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .decision_native import NativeDecisionService
from .runtime import JobCancelled, SpeechRuntime, WorkerBusy, validate_phrase
from .settings import WorkerSettings


class SynthesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=800)
    job_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class ContextItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    role: str = Field(max_length=20)
    text: str = Field(max_length=600)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pcm_base64: str = Field(max_length=341336)
    sample_rate: Literal[16000] = 16000
    turn_id: int = Field(ge=0)
    context: list[ContextItem] = Field(default_factory=list, max_length=4)


def create_app(settings: WorkerSettings | None = None, runtime: SpeechRuntime | None = None,
               decisions: NativeDecisionService | None = None) -> FastAPI:
    settings = settings or WorkerSettings()
    runtime = runtime or SpeechRuntime(settings)
    decisions = decisions or NativeDecisionService(settings)

    @asynccontextmanager
    async def lifespan(app):
        if len(settings.token) < 24:
            raise RuntimeError("VOICE_SPEECH_WORKER_TOKEN must contain at least 24 characters")
        await runtime.start()
        yield
        await decisions.close()
        await runtime.close()

    app = FastAPI(title="Cadence speech worker", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runtime = runtime

    async def authorize(authorization: str | None = Header(default=None)):
        expected = "Bearer " + settings.token
        if not settings.token or not authorization or not hmac.compare_digest(authorization.encode(), expected.encode()):
            raise HTTPException(401, "Invalid worker credential")

    @app.middleware("http")
    async def size_limit(request: Request, call_next):
        # Raw PCM is also checked while streaming. Bound JSON bodies before validation.
        limit = 400_000 if request.url.path == "/decide" else 4096 if request.url.path == "/synthesize" else settings.max_utterance_seconds * 32000
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            return JSONResponse({"detail": "Invalid content length"}, status_code=400)
        if declared < 0 or declared > limit:
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        if request.method == "POST" and request.url.path in {"/decide", "/synthesize"}:
            size = 0
            chunks = []
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    return JSONResponse({"detail": "Request too large"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        return await call_next(request)

    @app.exception_handler(WorkerBusy)
    async def busy_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503, headers={"Retry-After": "1"})

    @app.exception_handler(JobCancelled)
    async def cancelled_handler(request, exc):
        return JSONResponse({"detail": "job_cancelled"}, status_code=409)

    @app.get("/health/ready", dependencies=[Depends(authorize)])
    async def health():
        result = runtime.health()
        result["decisions"] = {"configured": decisions.configured, "model": settings.decision_model,
                               "access_verified": False, "note": "Run runtime_proof.py to verify provider access."}
        return JSONResponse(result, status_code=200 if result["ready"] else 503)

    @app.post("/transcribe", dependencies=[Depends(authorize)])
    async def transcribe(request: Request, x_sample_rate: int = Header(default=16000), x_job_id: str = Header()):
        if x_sample_rate != 16000:
            raise HTTPException(422, "Input must be 16 kHz mono PCM16")
        chunks = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > settings.max_utterance_seconds * 32000:
                raise HTTPException(413, "Utterance exceeds the configured duration limit")
            chunks.append(chunk)
        pcm = b"".join(chunks)
        if not pcm or len(pcm) % 2:
            raise HTTPException(422, "PCM must contain complete signed 16-bit samples")
        try:
            return await runtime.submit(x_job_id, "transcribe", pcm)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/synthesize", dependencies=[Depends(authorize)])
    async def synthesize(body: SynthesisRequest):
        try:
            text = validate_phrase(body.text, settings.speech_max_phrase_chars)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        result = await runtime.submit(body.job_id, "synthesize", text)
        return Response(result["pcm"], media_type="application/octet-stream", headers={
            "X-Sample-Rate": str(result["sample_rate"]), "X-Processing-Ms": str(result["processing_ms"]),
            "Cache-Control": "no-store", "X-Audio-Format": "pcm_s16le_mono",
        })

    @app.post("/cancel/{job_id}", dependencies=[Depends(authorize)])
    async def cancel(job_id: str):
        if len(job_id) > 100:
            raise HTTPException(422, "Invalid job id")
        return runtime.cancel(job_id)

    @app.post("/decide", dependencies=[Depends(authorize)])
    async def decide(body: DecisionRequest):
        try:
            pcm = base64.b64decode(body.pcm_base64, validate=True)
        except binascii.Error:
            raise HTTPException(422, "Invalid PCM encoding") from None
        if len(pcm) > 8 * 32000 or len(pcm) % 2:
            raise HTTPException(422, "Audio must contain at most eight seconds of complete PCM16 samples")
        # Deliberately independent of the GPU job queue and its inference thread.
        return await decisions.decide_audio(pcm, body.sample_rate, body.turn_id, [x.model_dump() for x in body.context])

    return app


app = create_app()
