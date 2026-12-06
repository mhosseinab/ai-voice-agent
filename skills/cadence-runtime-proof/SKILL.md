---
name: cadence-runtime-proof
description: Use when running Cadence's real GPU/provider proof, browser listening and latency acceptance, or controlled telephone verification. Do not trigger for offline unit tests.
---

# Cadence runtime proof

Read `README.md`, `apps/speech/README.md`, `docs/acceptance.md` and the latest `docs/verification.md` before starting. Use existing authorized resources; renting infrastructure, purchasing a number and placing calls require explicit user authorization.

For GPT-Live browser work, follow `docs/gpt-live.md`. Use a securely configured OpenAI project key, native WebRTC/client delegation and the existing business agent. No CUDA worker is required. Select the comparison profile explicitly and record the per-session provider/model. Native captions and RTP statistics are not rendered phrase acknowledgments or physical listening evidence. Keep callback writes behind the tracked application readback. The CUDA-worker requirements below apply only to the legacy GPU proof, not GPT-Live or hosted Qwen.

For Qwen, read `docs/qwen-eu.md` first. The Frankfurt conversation provider is integrated, but EU streaming speech remains blocked. `tools/qwen_eu_check.py` checks model metadata only; it does not run live audio acceptance. The GPU proof below requires explicit `VOICE_CONVERSATION_PROVIDER=gemini` and is not a substitute for EU Qwen speech.

Require a warmed CUDA worker, configured operator/worker credentials and provider key, plus a permitted English WAV: 0.5–30 seconds, mono PCM16 at 16 kHz. Inspect credential presence without printing values. Preserve the two Python environments and immutable model revisions.

Use the documented loopback-only Compose proof override, then run:

```bash
task runtime:proof -- --wav /absolute/path/caller.wav --worker http://127.0.0.1:8001 --output evidence/runtime-proof.json --reply-output evidence/reply.wav
```

This command transmits the supplied audio to configured runtime/provider services. Run it only as part of explicitly initiated live acceptance work. Keep audio and evidence out of version control. A nonzero result is a failed proof, not partial acceptance.

After a passing proof, follow the browser listening, interruption, callback and resilience gates in `docs/acceptance.md`. Keep automatic decision adaptation disabled until listening review. Separate acknowledgment timing proxies from acoustic measurements. Telephone testing follows browser acceptance and explicit call authorization.

Record passed, failed and not-run checks in `docs/verification.md`. Missing hardware, recording or credentials is a concrete blocker; do not substitute mock output. Preserve default sample-data labeling.
