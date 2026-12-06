"""One resident ASR/TTS pair, one inference thread, and a bounded cancellable queue."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import importlib.metadata
import re
import time
from typing import Any, Callable

import numpy as np

from .settings import WorkerSettings

CHATTERBOX_SOURCE_REVISION = "ab55923c27757c90cfcc407baa57dc25a7d25217"
PERTH_SOURCE_REVISION = "ff1c8ac55a976971245cdd53c18d6131ca00d993"
ALLOWED_TAGS = frozenset({"[chuckle]", "[laugh]"})


class WorkerBusy(Exception):
    pass


class JobCancelled(Exception):
    pass


def validate_phrase(text: str, max_chars: int = 400) -> str:
    text = " ".join(text.split())
    if not text or len(text) > max_chars:
        raise ValueError("Phrase must contain 1 to 400 characters")
    tags = re.findall(r"\[[^\]]*\]", text)
    if any(tag not in ALLOWED_TAGS for tag in tags) or "[" in re.sub(r"\[[^\]]*\]", "", text) or "]" in re.sub(r"\[[^\]]*\]", "", text):
        raise ValueError("Only [chuckle] and [laugh] tags are allowed")
    if len(tags) > 1:
        raise ValueError("At most one reaction tag is allowed per phrase")
    if not any(c.isalnum() for c in re.sub(r"\[[^\]]*\]", "", text)):
        raise ValueError("A reaction requires spoken text")
    if any(ord(c) < 32 for c in text):
        raise ValueError("Unsupported text control character")
    return text


def float_to_pcm(audio: Any) -> bytes:
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError("Model returned empty or non-finite audio")
    return np.clip(np.rint(samples * 32767), -32768, 32767).astype("<i2").tobytes()


class ResidentModels:
    """Imports GPU libraries only when the live worker is started."""

    def __init__(self, settings: WorkerSettings):
        self.settings = settings
        self.output_sample_rate = 0
        self.metrics: dict[str, Any] = {}

    def load_and_warm(self) -> None:
        import torch
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        from faster_whisper import WhisperModel
        from huggingface_hub import snapshot_download

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU is required by this pilot configuration")
        if not re.fullmatch(r"[a-f0-9]{40}", self.settings.asr_revision) or not re.fullmatch(r"[a-f0-9]{40}", self.settings.tts_revision):
            raise RuntimeError("Use immutable 40-character model revision hashes")
        torch.cuda.reset_peak_memory_stats()
        started = time.monotonic()
        asr_path = snapshot_download(repo_id=self.settings.asr_model, revision=self.settings.asr_revision,
                                     cache_dir=self.settings.model_cache, local_files_only=self.settings.hf_offline,
                                     allow_patterns=["*.bin", "*.json", "*.txt"])
        tts_path = snapshot_download(repo_id=self.settings.tts_model, revision=self.settings.tts_revision,
                                     cache_dir=self.settings.model_cache, local_files_only=self.settings.hf_offline,
                                     allow_patterns=["*.safetensors", "*.json", "*.txt", "*.pt", "*.model"])
        self.asr = WhisperModel(asr_path, device="cuda", compute_type=self.settings.asr_compute_type,
                                local_files_only=True, num_workers=1)
        self.tts = ChatterboxTurboTTS.from_local(tts_path, device="cuda")
        if self.settings.reference_voice_path:
            # Only a deployment-supplied authorized file; never caller-supplied paths.
            self.tts.prepare_conditionals(self.settings.reference_voice_path)
        if self.tts.conds is None:
            raise RuntimeError("Pinned model has no stock voice; supply an authorized reference voice")
        self.output_sample_rate = int(self.tts.sr)
        self.metrics["load_ms"] = round((time.monotonic() - started) * 1000, 2)
        self.metrics["device"] = torch.cuda.get_device_name(0)
        started = time.monotonic()
        self.transcribe(bytes(16000 * 2))
        self.metrics["warm_asr_ms"] = round((time.monotonic() - started) * 1000, 2)
        started = time.monotonic()
        self.synthesize("Hello. I can help with a question about our services.")
        torch.cuda.synchronize()
        self.metrics["warm_tts_ms"] = round((time.monotonic() - started) * 1000, 2)
        # PyTorch excludes CTranslate2 and driver allocations; report both explicitly.
        free, total = torch.cuda.mem_get_info()
        self.metrics["pytorch_peak_allocated_bytes"] = torch.cuda.max_memory_allocated()
        self.metrics["device_used_bytes_after_warmup"] = total - free
        self.metrics["device_total_bytes"] = total

    def transcribe(self, pcm: bytes) -> dict:
        started = time.monotonic()
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        segments, _info = self.asr.transcribe(samples, language="en", beam_size=1,
                                             vad_filter=False, condition_on_previous_text=False)
        # faster-whisper is lazy: consume the generator while this thread owns the GPU.
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return {"text": text, "language": "en", "duration_ms": len(samples) / 16,
                "processing_ms": round((time.monotonic() - started) * 1000, 2)}

    def synthesize(self, text: str) -> dict:
        import torch
        started = time.monotonic()
        with torch.inference_mode():
            waveform = self.tts.generate(text)  # complete phrase waveform, not native streaming
        samples = waveform.detach().cpu().numpy().reshape(-1)
        if len(samples) > self.output_sample_rate * 60:
            raise ValueError("Model output exceeded the one-minute phrase limit")
        pcm = float_to_pcm(samples)
        return {"pcm": pcm, "sample_rate": self.output_sample_rate,
                "processing_ms": round((time.monotonic() - started) * 1000, 2)}


@dataclass
class Job:
    job_id: str
    operation: str
    payload: Any
    future: asyncio.Future
    cancelled: bool = False
    running: bool = False


class SpeechRuntime:
    def __init__(self, settings: WorkerSettings, model_factory: Callable = ResidentModels):
        self.settings = settings
        self.models = model_factory(settings)
        self.queue: asyncio.Queue[Job | None] = asyncio.Queue(maxsize=settings.max_queued_jobs)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cadence-gpu")
        self.jobs: dict[str, Job] = {}
        self.cancelled_ids: dict[str, float] = {}
        self.state = "loading"
        self.failure: str | None = None
        self._runner: asyncio.Task | None = None
        self._warm_task: asyncio.Task | None = None

    async def start(self) -> None:
        self._warm_task = asyncio.create_task(self._load(), name="speech-model-warmup")

    async def _load(self) -> None:
        try:
            await asyncio.get_running_loop().run_in_executor(self.executor, self.models.load_and_warm)
            self.state = "ready"
            self._runner = asyncio.create_task(self._process(), name="speech-job-processor")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.state = "failed"
            # Only exception class; no provider body, local path or secret in public diagnostics.
            self.failure = f"model_initialization_failed:{type(exc).__name__}"

    def health(self) -> dict:
        versions = {}
        for package in ("faster-whisper", "chatterbox-tts", "torch", "torchaudio", "google-genai"):
            try:
                versions[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                versions[package] = "not_installed"
        return {"ready": self.state == "ready", "status": self.state, "reason": self.failure,
                "output_sample_rate": self.models.output_sample_rate,
                "models": {"asr": self.settings.asr_model, "asr_revision": self.settings.asr_revision,
                           "tts": self.settings.tts_model, "tts_revision": self.settings.tts_revision,
                           "chatterbox_source_revision": CHATTERBOX_SOURCE_REVISION,
                           "perth_source_revision": PERTH_SOURCE_REVISION},
                "versions": versions, "warm_metrics": self.models.metrics,
                "queue_depth": self.queue.qsize(), "running_jobs": sum(j.running for j in self.jobs.values())}

    async def submit(self, job_id: str, operation: str, payload: Any) -> dict:
        if self.state != "ready":
            raise WorkerBusy("speech_worker_not_ready")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", job_id):
            raise ValueError("Invalid job id")
        if operation not in {"transcribe", "synthesize"}:
            raise ValueError("Unknown operation")
        self._prune_cancellations()
        if job_id in self.jobs:
            raise WorkerBusy("job_id_already_in_use")
        if job_id in self.cancelled_ids:
            raise JobCancelled("job_cancelled_before_submission")
        future = asyncio.get_running_loop().create_future()
        job = Job(job_id, operation, payload, future)
        try:
            self.queue.put_nowait(job)
        except asyncio.QueueFull:
            raise WorkerBusy("speech_queue_full") from None
        self.jobs[job_id] = job
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            self.cancel(job_id)
            # Mark observed if the HTTP handler is gone; actor still owns the job.
            if future.done() and not future.cancelled():
                future.exception()
            raise

    def _prune_cancellations(self) -> None:
        cutoff = time.monotonic() - 60
        self.cancelled_ids = {k: v for k, v in self.cancelled_ids.items() if v >= cutoff}
        while len(self.cancelled_ids) > 512:
            self.cancelled_ids.pop(next(iter(self.cancelled_ids)))

    def cancel(self, job_id: str) -> dict:
        self._prune_cancellations()
        self.cancelled_ids[job_id] = time.monotonic()
        job = self.jobs.get(job_id)
        if job:
            job.cancelled = True
            if not job.future.done():
                job.future.set_exception(JobCancelled("job_cancelled"))
        return {"job_id": job_id, "cancelled": True, "inference_may_still_be_running": bool(job and job.running)}

    async def _process(self) -> None:
        while True:
            job = await self.queue.get()
            if job is None:
                self.queue.task_done()
                return
            try:
                if job.cancelled:
                    continue
                job.running = True
                operation = getattr(self.models, job.operation)
                result = await asyncio.get_running_loop().run_in_executor(self.executor, operation, job.payload)
                # Cancellation cannot forcibly abort GPU kernels. Never return stale results.
                if not job.cancelled and not job.future.done():
                    job.future.set_result(result)
            except Exception:
                if not job.future.done():
                    job.future.set_exception(RuntimeError("speech_inference_failed"))
            finally:
                job.running = False
                self.jobs.pop(job.job_id, None)
                self.queue.task_done()

    async def close(self) -> None:
        self.state = "stopping"
        for job_id in list(self.jobs):
            self.cancel(job_id)
        if self._warm_task is not None:
            self._warm_task.cancel()
            await asyncio.gather(self._warm_task, return_exceptions=True)
        if self._runner is not None:
            await self.queue.put(None)
            await self._runner
        # Finish the one possible in-flight inference before releasing the process.
        await asyncio.to_thread(self.executor.shutdown, wait=True, cancel_futures=True)
