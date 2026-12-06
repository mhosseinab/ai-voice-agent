# CSM-1B audition — prepared, inference not run

This is a standalone experiment, outside the application and existing speech-worker environments. It does not integrate CSM into Cadence, rent infrastructure, start a service, or execute callbacks. All six replies use fictional Northstar Studio facts. The public CSM-1B base model is not Sesame's complete fine-tuned demo assistant.

The runner follows the official native [Transformers CSM interface](https://huggingface.co/docs/transformers/model_doc/csm), verified against version 5.24.1. `models.json` pins the model snapshot; `requirements.lock` pins the independent Python 3.12 environment. The root application lock and the existing worker lock are unchanged. This isolated experiment lives under `experiments/` because neither production environment should acquire its Torch/Transformers dependencies.

## What is ready

- `cases.json`: greeting, hours, services, account-registration clarification, complaint repair, and exact callback readback. The supplied caller lines are recording prompts, not recordings.
- `tools/csm_audition.py`: offline preparation/preflight, explicit model download, CUDA inference, latency evidence, WAV files, a local listening page and an empty human scorecard.
- Two conditions: **voice only** (one fixed voice anchor), and **with caller context** (the identical anchor plus the matching caller's recording/transcript).
- Paired seeds and unchanged sampling settings; three warm repeats per case/condition by default. The first request is recorded separately as cold. Six cases × two conditions × three repeats plus one cold request means 37 generations. Use `--repeats 1` for the first short audition.

No sample audio, quality score, GPU result or latency result is fabricated by preparation. The code and lockfile are prepared/offline-validated, not CUDA-validated.

## Access needed

1. **An existing GPU host:** SSH hostname/user and an existing SSH-key path, or an operator who can run these commands. A BF16-capable NVIDIA CUDA GPU is required; CPU fallback is disabled. A 24 GB RTX 4090 is a reasonable initial test allocation, not a verified minimum or latency guarantee. The NVIDIA driver must support the CUDA build in the pinned PyTorch wheel (the current lock resolves CUDA 13.2 user-space dependencies). Do not upgrade the host driver automatically. Allow writable model-cache/output space; reserve roughly 30 GiB initially and check actual disk use. No GPU is rented or selected by this experiment.
2. **Hugging Face access:** the operator must accept the access conditions for [sesame/csm-1b](https://huggingface.co/sesame/csm-1b). Provision a read token securely as `HF_TOKEN` on that host, or use its existing Hugging Face login. Do not paste a token into chat, CLI arguments, manifests or source files. This native Transformers route loads the checkpoint/tokenizer from the CSM repository; it does not separately request the Llama repository used by the original upstream Python implementation. Account approval remains unverified until download succeeds.
3. **A voice reference:** a clean 5–15 second English recording whose speaker has authorized this use, plus an exact transcript. Set `authorized=true` only for material you are allowed to use. No specific Sesame demo voice is included or promised. An upstream example prompt can be considered if you choose to use it under its applicable terms; it is not selected or downloaded automatically for impersonation.
4. **Optional contextual comparison:** record the six caller prompts in `cases.json`, using a second speaker if possible. Each must have its exact transcript. Voice-only audition needs only the voice reference. No real customer audio is needed.

All reference files must be mono PCM16 WAV at 24 kHz and 0.5–20 seconds. Reference recordings remain in their supplied locations; the runner does not copy them into the audition output. Generated audition speech is intentionally saved for listening. Keep references, manifests containing private data, outputs and Hugging Face caches outside version control.

## Prepare locally — offline

From the repository root:

```bash
.venv/bin/python tools/csm_audition.py --prepare \
  --output evidence/csm-audition-plan
.venv/bin/python tools/csm_audition.py --check
```

Preparation creates a plan and `context.example.json`, with authorization initially false. It refuses to overwrite existing output. `--check` inspects Python, installed package versions, `nvidia-smi` and token presence only. It does not authenticate to Hugging Face, download weights, or prove CUDA inference. A missing GPU/environment is an explicit blocked result.

## Set up on an existing approved host

Run from the repository root. Do not install into `.venv` or `apps/speech`:

```bash
uv venv experiments/csm-audition/.venv --python 3.12
uv pip sync experiments/csm-audition/requirements.lock \
  --python experiments/csm-audition/.venv/bin/python
experiments/csm-audition/.venv/bin/python tools/csm_audition.py --check
```

The setup downloads Python packages, including large CUDA libraries. It has not been installed or smoke-tested on a CUDA host here. This step does not change system drivers.

After provisioning approved Hugging Face access, explicitly cache the pinned checkpoint:

```bash
experiments/csm-audition/.venv/bin/python tools/csm_audition.py --download
```

This is the only audition command that downloads weights. The runner selects the native Transformers files rather than the separate original `ckpt.pt`. Actual execution uses `local_files_only=True` and never silently changes the model revision. No custom Hub code or optimized Hub kernels are enabled.

Create your private context manifest from `context.example.json`, set absolute audio paths/exact transcripts, and confirm authorization. For a voice-only first audition, caller context can remain unconfigured:

```bash
experiments/csm-audition/.venv/bin/python tools/csm_audition.py --run \
  --conditions voice_only --repeats 1 \
  --context /absolute/path/private-context.json \
  --output evidence/csm-voice-first
```

For both conditions, all six caller references must be supplied:

```bash
experiments/csm-audition/.venv/bin/python tools/csm_audition.py --run \
  --conditions both --repeats 3 \
  --context /absolute/path/private-context.json \
  --output evidence/csm-context-comparison
```

Use a fresh output directory each time. Generation is capped at 250 new audio frames (approximately 20 seconds); clips near that cap are flagged as possibly truncated and require review. Inference failures stop the run, save partial evidence and return nonzero. Generated files are not marked as accepted until a human has listened.

## Listening and latency decision

Open the generated `listen.html` locally. It uses native browser audio controls and randomized clip labels. Rate the first warm repeat per case/condition in `scorecard.csv` before opening `blind-key.json` or `report.json`. Other repeats remain available for variation checks. Rate naturalness, context-appropriate prosody, voice consistency and exact wording. Check names, hours and email readback carefully; any missing/changed critical detail fails that clip. Complaints should sound calm, without inappropriate laughter. Aesthetic acceptance is your judgment; do not invent automatic quality scores.

`report.json` records cold versus warm runs, model-load time, preprocessing, complete-waveform generation/host transfer time, duration, real-time factor, waveform level, hashes and PyTorch memory peaks. RTF is **generation seconds ÷ audio seconds**, so lower is better. CUDA is synchronized around measurements. Preparation/file writing are separated from generation timing. The aggregate p50/p95 describes this mixed short-script workload; the small sample is not a production SLA or robust tail-latency estimate. PyTorch memory peaks omit driver/other-process allocations.

**`first_playable_chunk_ms` and end-to-end voice latency stay null.** The native reference API returns a completed waveform; wrapping that result into small packets would not prove incremental generation. `request_to_waveform_ms` is a local earliest-waveform availability measurement, not microphone-to-speaker latency. We must benchmark an actual streaming implementation and browser path separately before integration. Better voice quality alone does not solve Cadence's current delay.

Proceed only if the listening pass improves on the Qwen voice and the measured latency gives us a credible route toward the existing end-to-end targets (p50 ≤1.5 seconds, p95 ≤3 seconds). No comparative win is claimed until both systems are measured under a comparable setup. This audition does not require retraining, Vapi, Gemini, Alibaba keys, a public endpoint, or a running Cadence session.
