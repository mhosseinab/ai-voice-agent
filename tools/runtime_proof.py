#!/usr/bin/env python3
"""Run real ASR -> hosted reply -> Chatterbox + native decision checks on a GPU host.

No test doubles or model downloads are used by this script. The worker must be
running and warmed. A caller WAV must be supplied explicitly; output evidence
contains its transcript. This is not a browser first-audible latency benchmark.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import uuid
import wave

import httpx


class ProofFailure(Exception):
    """A safe, application-authored failure message."""


async def sample_vram(samples: list[int]) -> None:
    while True:
        try:
            process = await asyncio.create_subprocess_exec(
                "nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await asyncio.wait_for(process.communicate(), timeout=2)
            if process.returncode == 0:
                # All device memory; includes other processes. Record, do not call it app VRAM.
                samples.append(sum(int(x.strip()) for x in output.decode().splitlines() if x.strip()))
        except (FileNotFoundError, ValueError):
            return
        except TimeoutError:
            process.kill()
            await process.wait()
            return
        await asyncio.sleep(0.2)


async def run(args) -> dict:
    from dotenv import load_dotenv
    load_dotenv()
    if os.environ.get("VOICE_CONVERSATION_PROVIDER", "qwen") != "gemini":
        raise ProofFailure("This proof targets the legacy GPU/Gemini path. Qwen EU speech is not enabled; use tools/qwen_eu_check.py for model availability.")
    from pydantic_ai import Agent
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    token = os.environ.get("VOICE_SPEECH_WORKER_TOKEN", "")
    key = os.environ.get("GEMINI_API_KEY", os.environ.get("VOICE_GEMINI_API_KEY", ""))
    if not token or not key:
        raise ProofFailure("Set VOICE_SPEECH_WORKER_TOKEN and GEMINI_API_KEY")
    with wave.open(str(args.wav), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
            raise ProofFailure("Input WAV must be mono 16-bit 16000 Hz PCM")
        if not 0.5 <= wav.getnframes() / 16000 <= 30:
            raise ProofFailure("Input WAV must contain 0.5–30 seconds")
        pcm = wav.readframes(wav.getnframes())
    model = os.environ.get("VOICE_CONVERSATION_MODEL", "gemini-3.5-flash-lite")
    # Config accepts both provider-qualified and plain Google model IDs.
    model = model.removeprefix("google-gla:").removeprefix("google:")
    report = {"timestamp": datetime.now(timezone.utc).isoformat(), "kind": "live_runtime_proof",
              "browser_latency_benchmark": False, "input_duration_ms": len(pcm) / 32,
              "conversation_model": model, "checks": {}, "timings_ms": {}}
    memory_samples: list[int] = []
    monitor = asyncio.create_task(sample_vram(memory_samples))
    decision_task = None
    stage = "worker_readiness"
    try:
        async with httpx.AsyncClient(base_url=args.worker.rstrip("/"), timeout=120, trust_env=False,
                                     headers={"Authorization": "Bearer " + token}) as client:
            ready = await client.get("/health/ready")
            ready.raise_for_status()
            report["worker"] = ready.json()
            if not report["worker"].get("ready"):
                raise ProofFailure("Worker is not warmed")
            async def decision():
                response = await client.post("/decide", json={
                    "pcm_base64": base64.b64encode(pcm[-8 * 32000:]).decode(),
                    "sample_rate": 16000, "turn_id": 1, "context": [],
                })
                response.raise_for_status()
                return response.json()
            decision_task = asyncio.create_task(decision())
            stage = "speech_recognition"
            started = time.monotonic()
            response = await client.post("/transcribe", content=pcm, headers={
                "Content-Type": "application/octet-stream", "X-Sample-Rate": "16000",
                "X-Job-Id": "proof-asr-" + uuid.uuid4().hex,
            })
            response.raise_for_status()
            transcription = response.json()
            report["timings_ms"]["transcribe_request"] = round((time.monotonic() - started) * 1000, 2)
            report["transcription"] = transcription
            report["checks"]["asr_nonempty"] = bool(transcription.get("text", "").strip())
            if not report["checks"]["asr_nonempty"]:
                raise ProofFailure("ASR returned an empty transcript")
            stage = "conversational_model"
            agent = Agent(GoogleModel(model, provider=GoogleProvider(api_key=key)),
                          instructions="This is a voice runtime check. Briefly acknowledge the caller's request in one short English sentence. Do not claim any business action occurred.")
            started = time.monotonic()
            result = await agent.run(transcription["text"], model_settings={"max_tokens": 150})
            report["timings_ms"]["conversation_request"] = round((time.monotonic() - started) * 1000, 2)
            reply = str(result.output).strip()
            report["reply"] = reply
            usage = result.usage()
            report["conversation_usage"] = {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
            report["checks"]["conversation_nonempty"] = bool(reply)
            if not reply or len(reply) > 400:
                raise ProofFailure("Reply was empty or exceeded the phrase limit")
            stage = "speech_synthesis"
            started = time.monotonic()
            response = await client.post("/synthesize", json={"text": reply, "job_id": "proof-tts-" + uuid.uuid4().hex})
            response.raise_for_status()
            report["timings_ms"]["synthesize_request"] = round((time.monotonic() - started) * 1000, 2)
            rate = int(response.headers["X-Sample-Rate"])
            output_pcm = response.content
            report["tts"] = {"sample_rate": rate, "samples": len(output_pcm) // 2,
                             "audio_duration_ms": len(output_pcm) / 2 / rate * 1000,
                             "processing_ms": float(response.headers["X-Processing-Ms"])}
            report["checks"]["tts_pcm_valid"] = bool(output_pcm) and len(output_pcm) % 2 == 0
            report["tts"]["real_time_factor"] = report["tts"]["processing_ms"] / report["tts"]["audio_duration_ms"]
            if args.reply_output:
                args.reply_output.parent.mkdir(parents=True, exist_ok=True)
                with wave.open(str(args.reply_output), "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(rate)
                    wav.writeframes(output_pcm)
            stage = "native_audio_decision"
            decision_result = await decision_task
            report["decision"] = decision_result
            report["checks"]["native_audio_decision"] = decision_result.get("status") == "available" and bool(decision_result.get("native"))
            report["passed"] = all(report["checks"].values())
            report["remaining_gates"] = ["Listen for correct wording and voice quality", "Measure browser first-audible latency and interruption stop", "Run 30-minute resilience scenarios", "Verify real inbound/outbound phone tests"]
    except Exception as exc:
        report.update(passed=False, error_type=type(exc).__name__, error_stage=stage)
        if isinstance(exc, ProofFailure):
            report["message"] = str(exc)
        elif isinstance(exc, httpx.HTTPStatusError):
            report["http_status"] = exc.response.status_code
            report["message"] = "The runtime service rejected this stage. Inspect its readiness and operator logs."
        else:
            report["message"] = "This stage failed. Check service readiness and provider access; provider exception bodies are excluded."
    finally:
        if decision_task and not decision_task.done():
            decision_task.cancel()
            await asyncio.gather(decision_task, return_exceptions=True)
        monitor.cancel()
        await asyncio.gather(monitor, return_exceptions=True)
        report["observed_device_peak_memory_mib"] = max(memory_samples) if memory_samples else None
        report["memory_measurement"] = "Sampled all-device memory during this proof; not an isolated per-process or startup peak."
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", required=True, type=Path)
    parser.add_argument("--worker", default=os.environ.get("VOICE_SPEECH_WORKER_URL", "http://127.0.0.1:8001"))
    parser.add_argument("--output", type=Path, default=Path("evidence/runtime-proof.json"))
    parser.add_argument("--reply-output", type=Path)
    args = parser.parse_args()
    try:
        report = asyncio.run(run(args))
    except Exception as exc:
        # No provider exception bodies or credentials in failure artifacts.
        report = {"passed": False, "error_type": type(exc).__name__,
                  "message": str(exc) if isinstance(exc, ProofFailure) else "Runtime proof failed. Check the input WAV and provider configuration.",
                  "timestamp": datetime.now(timezone.utc).isoformat()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"{'PASS' if report['passed'] else 'FAIL'}: {args.output}")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
