# Speech worker

This process owns one resident faster-whisper large-v3-turbo and one Chatterbox Turbo on CUDA. It also owns the official Gemini Decisions client. Decisions are HTTP calls outside the GPU inference queue.

The split is necessary: PydanticAI 2.76.0's Google extra requires google-genai below version 3, while the native Decisions API requires 3.2 or later. The application uses 2.34.0; this service uses 3.6.1. Do not combine these dependency environments.

## Run

Use the root GPU Compose profile. Set a random `VOICE_SPEECH_WORKER_TOKEN` of at least 24 characters and `GEMINI_API_KEY`. Keep port 8001 internal. GPU allocation must expose a working NVIDIA driver and CUDA device; the pinned Torch/CTranslate2 stack supplies CUDA 12 user-space libraries and cuDNN 9. No CPU fallback is claimed.

`VOICE_MODEL_CACHE` defaults to `/models`. First startup downloads pinned weights, then loads and warms both models. `/health/ready` returns 503 until this finishes. If a stock conditioning file is absent, readiness fails; `VOICE_REFERENCE_VOICE_PATH` may identify a deployment-supplied authorized audio file. Caller inputs never choose files or voices.

The default model revisions are immutable and recorded in health/export evidence:

| Component | Pin |
| --- | --- |
| Chatterbox code | `ab55923c27757c90cfcc407baa57dc25a7d25217` |
| Perth watermark code | `ff1c8ac55a976971245cdd53c18d6131ca00d993` |
| Chatterbox Turbo weights | `749d1c1a46eb10492095d68fbcf55691ccf137cd` |
| faster-whisper Turbo weights | `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` |

`requirements.lock` resolves transitive dependencies for Python 3.11. Regenerate with `uv pip compile requirements.in --override requirements-overrides.txt --python-version 3.11 --output-file requirements.lock` in this directory. The override replaces upstream's moving Perth reference with an immutable commit.

## Behavior

- `/transcribe`: raw 16 kHz mono PCM16, bounded to 30 seconds; transcript and measured processing time.
- `/synthesize`: one short text phrase; complete PCM waveform with `X-Sample-Rate` and `X-Processing-Ms`. This is phrase-level synthesis, not native incremental TTS.
- `/cancel/{job_id}`: cancels queued work and rejects the result of in-flight work. GPU kernels already running may finish; a cancelled job never delivers audio.
- `/decide`: bounded caller audio plus recent conversation data, using native typed decisions. Unavailable or weak evidence produces null rubric values. The score can be fractional because the provider returns a probability-weighted rubric level. Its 0–100 display value is `25 × score`, not an emotion probability.

All routes require the worker bearer token. Audio stays in bounded memory; there are no stored recordings. The inference thread serializes GPU work, the queue holds at most two waiting jobs, and decision requests have a separate 1.2-second deadline with no retries.

## Verification boundary

Unit tests exercise queue cancellation, input bounds, normalization, and HTTP contracts with substitute model/client objects. They do **not** verify voice quality, CUDA compatibility, model download availability, latency, VRAM capacity, or paid API access. Run `tools/runtime_proof.py` on the configured host before accepting a live session.

Health reports PyTorch peak allocation separately from total device memory used after warm-up. PyTorch's number excludes CTranslate2 and driver allocations; it is not whole-process peak VRAM. The proof script samples device memory through `nvidia-smi` when that command is available.

## Primary references

- [Official native Decisions API](https://aistudio.google.com/docs/decisions-api)
- [Official Google codelab](https://codelabs.developers.google.com/getting-started-with-gemini-decisions-api)
- [Pinned Chatterbox implementation](https://github.com/resemble-ai/chatterbox/blob/ab55923c27757c90cfcc407baa57dc25a7d25217/src/chatterbox/tts_turbo.py)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- [Turbo weights](https://huggingface.co/ResembleAI/chatterbox-turbo)
