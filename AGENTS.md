# Cadence contributor guide

Read `README.md`, `docs/protocol.md`, and `docs/acceptance.md` before changing runtime behavior.

## Local checks

- `uv sync --locked` installs the Python 3.12 application and test environment.
- `.venv/bin/python -m pytest -q` runs offline application/contract checks.
- `.venv/bin/python -m ruff check apps/agent apps/speech/speech_worker tools scripts tests` checks fatal Python issues.
- `npm ci` then `npm test --workspace @cadence/dashboard` and `npm run build --workspace @cadence/dashboard` verify the UI.
- `bash tools/dev.sh` serves the sample app on loopback port 8000.

## Monorepo tools and skills

Read `docs/monorepo.md` for workspace ownership and task commands. `task check` runs the full offline gate. Python 3.12 lives in the root uv workspace; `apps/speech` remains an independent Python 3.11 environment.

Repo-owned skills live in `skills/` because this checkout's `.agents` directory is managed/read-only. Load the matching file when its workflow applies:

- [cadence-development](skills/cadence-development/SKILL.md): application, dashboard, worker or tooling changes.
- [cadence-runtime-proof](skills/cadence-runtime-proof/SKILL.md): explicitly initiated real GPU/provider and voice acceptance work.

On a normal writable checkout, link `skills/` as `.agents/skills` for automatic Codex discovery. Do not copy personal skill collections or modify global agent configuration as part of application work.

## Boundaries to preserve

The app and speech worker use deliberately separate Python environments. Do not merge their Google SDK or Starlette dependencies. Keep model revisions immutable and update the matching lockfile when changing dependencies.

PydanticAI owns the live business-tool loop. Pipecat owns audio/VAD frames. The worker owns GPU inference and the native audio-decision API. Keep extension points narrow; no generic plugin runtime is needed for this pilot.

Cancellation must change the generation gate before awaiting anything. Running GPU jobs may complete after cancellation; never send their stale results. Use rendered audio acknowledgments for audible history. Do not infer a last-heard word from elapsed waveform duration.

A callback needs validated details, a completed exact readback and explicit caller confirmation. Store the request atomically under its stable idempotency key. Completed business state survives interruption. Reconnects replay events, never audio or tool execution.

Audio decisions can be unavailable. Preserve null evidence/score semantics, source turn, age and native confidence semantics. Never carry laughter permission between turns. Default adaptation remains disabled pending a listening pass.

Tests use fakes only where labeled; they do not prove GPU inference, provider access, speech quality, live latency or real phone behavior. Reproduce concrete cancellation/protocol/auth regressions with meaningful tests. Live calls and paid-provider checks are separate explicitly initiated acceptance work.

Do not commit credentials, callback databases, raw customer audio or test evidence containing customer data. Raw audio is memory-only by default. The built-in Northstar business file is fictional and must remain labeled as sample data.

Run only one application process and admit only one session until concurrency is deliberately redesigned and measured.
