#!/usr/bin/env python3
"""Explicit paid-provider proof through the app's real browser audio protocol.

Streams a supplied WAV; does not impersonate a physical microphone or certify
audibility. It never sends playback acknowledgments for audio it only received.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import time
import wave
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import connect

from voice_agent.config import Settings
from voice_agent.protocol import AudioPacket, pack_audio, unpack_audio


async def prove(args):
    settings = Settings()
    with wave.open(str(args.wav), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            raise ValueError("Supply mono PCM16 WAV at 16000 Hz")
        if not 0.5 <= source.getnframes() / 16000 <= 30:
            raise ValueError("Supply 0.5–30 seconds of audio")
        pcm = source.readframes(source.getnframes())
    report = {"kind": "qwen_live_protocol_proof", "passed": False,
              "input_kind": "synthetic_audio" if args.synthetic_input else "supplied_recording",
              "physical_microphone_verified": False, "browser_playback_verified": False,
              "conversation_region": "eu-central-1", "conversation_scope": settings.qwen_inference_scope,
              "speech_region": "ap-southeast-1", "decision_input_kind": "transcript"}
    base = args.base_url.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use an HTTP(S) app base URL without credentials")
    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
    session_id = None
    started = time.monotonic()
    async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=10) as client:
        try:
            health = (await client.get("/health/ready")).json()
            if not health.get("ready") or health.get("mode") != "live":
                raise ValueError("Live app is not ready")
            login = await client.post("/auth/login", json={"token": settings.operator_token})
            login.raise_for_status()
            created = await client.post("/sessions", json={"mode": "live"})
            created.raise_for_status()
            session = created.json()
            session_id = session["session_id"]
            protocols = ["cadence.v1", "credential." + session["credential"]]
            phrases, audio = {}, {}
            generation = 0
            async with (
                connect(ws_base + f"/ws/sessions/{session_id}/events", subprotocols=protocols, origin=base, proxy=None) as events,
                connect(ws_base + f"/ws/sessions/{session_id}/audio", subprotocols=protocols, origin=base, proxy=None) as media,
            ):
                async def read_events():
                    nonlocal generation
                    async for raw in events:
                        event = json.loads(raw)
                        generation = max(generation, event.get("generation_id") or 0)
                        kind, data = event["event_type"], event["data"]
                        if kind == "transcript.final": report["transcript"] = data["text"]
                        elif kind == "assistant.text.delta": report["reply"] = report.get("reply", "") + data["text"]
                        elif kind == "assistant.phrase.ready": phrases[(event["generation_id"], data["phrase_id"])] = data
                        elif kind == "assistant.phrase.completed": phrases[(event["generation_id"], data["phrase_id"])]["total_samples"] = data["total_samples"]
                        elif kind == "decision.updated": report["decision"] = data
                        elif kind == "metrics.updated": report["metrics"] = data
                        elif kind == "error": raise RuntimeError("App error: " + data.get("code", "unknown"))

                async def read_audio():
                    async for raw in media:
                        packet = unpack_audio(raw)
                        if packet.kind != 2:
                            raise ValueError("Invalid assistant packet")
                        key = (packet.generation, packet.phrase)
                        item = audio.setdefault(key, {"pcm": bytearray(), "sequence": 0, "final": False, "rate": packet.sample_rate})
                        if packet.sequence != item["sequence"] or packet.sample_offset != len(item["pcm"]) // 2 or packet.sample_rate != item["rate"]:
                            raise ValueError("Discontinuous returned audio")
                        item["sequence"] += 1
                        item["pcm"].extend(packet.pcm)
                        item["final"] = bool(packet.flags & 1)

                readers = [asyncio.create_task(read_events()), asyncio.create_task(read_audio())]
                try:
                    await events.send(json.dumps({"event_type": "control.resume", "data": {}}))
                    await asyncio.sleep(0.2)
                    source = bytes(16000) + pcm + bytes(48000)  # 0.5s preroll, 1.5s VAD endpoint.
                    source += bytes((-len(source)) % 640)
                    deadline = time.monotonic()
                    for sequence, offset in enumerate(range(0, len(source), 640)):
                        for reader in readers:
                            if reader.done(): await reader
                        await media.send(pack_audio(AudioPacket(kind=1, generation=generation, phrase=0,
                            sequence=sequence, sample_offset=offset // 2, sample_rate=16000, pcm=source[offset:offset+640])))
                        deadline += 0.02
                        await asyncio.sleep(max(0, deadline - time.monotonic()))
                    async with asyncio.timeout(60):
                        while True:
                            for reader in readers:
                                if reader.done(): await reader
                            complete = bool(phrases) and all(key in audio and audio[key]["final"] and len(audio[key]["pcm"]) // 2 == phrase["total_samples"] for key, phrase in phrases.items())
                            decision = (report.get("decision") or {}).get("business_decision") or {}
                            if complete and report.get("metrics", {}).get("output_tokens", 0) > 0 and decision.get("status") == "available":
                                break
                            await asyncio.sleep(0.05)
                    report["audio_samples"] = sum(len(item["pcm"]) // 2 for item in audio.values())
                    report["audio_sample_rate"] = 24000
                    report["phrase_count"] = len(phrases)
                    report["passed"] = bool(report.get("transcript") and report.get("reply") and report["audio_samples"])
                    if args.reply_output:
                        args.reply_output.parent.mkdir(parents=True, exist_ok=True)
                        with wave.open(str(args.reply_output), "wb") as output:
                            output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                            output.writeframes(b"".join(bytes(audio[key]["pcm"]) for key in sorted(audio)))
                finally:
                    for reader in readers: reader.cancel()
                    for reader in readers:
                        with contextlib.suppress(asyncio.CancelledError, Exception): await reader
        except Exception as exc:
            report["error_type"] = type(exc).__name__
            if isinstance(exc, httpx.HTTPStatusError): report["http_status"] = exc.response.status_code
        finally:
            if session_id:
                with contextlib.suppress(httpx.HTTPError): await client.post(f"/sessions/{session_id}/stop")
    report["elapsed_seconds"] = round(time.monotonic() - started, 2)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path("evidence/qwen-runtime-proof.json"))
    parser.add_argument("--reply-output", type=Path)
    parser.add_argument("--synthetic-input", action="store_true")
    args = parser.parse_args()
    report = asyncio.run(prove(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__": main()
