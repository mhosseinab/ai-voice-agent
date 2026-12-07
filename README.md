# Cadence

Non-technical operators manage the agent in four places: **Knowledge** (business name, opening hours and documents, including Word/PDF upload), **Agent** (language, manner, reply timing, voice and extra instructions), **Voice lab** (talk to the draft before callers hear it) and **Conversations** (what callers asked, with anything the agent didn't know flagged for an answer). Edits save as a draft automatically; **Review & go live** publishes them and the previous version stays restorable. See [operator console](docs/agent-configuration.md).

Voice lab now has a per-session **GPT-Live / Qwen pipeline** selector, plus a GPT-Live model selector. The local deployment defaults to GPT-Live in Farsi (`VOICE_LANGUAGE=fa`) with the existing Frankfurt business agent. The configured business source is loaded before delegated answers; the supplied Northstar source remains fictional sample data until replaced with approved information. The Qwen streaming comparison requires English mode. See [GPT-Live setup, comparison and playback boundaries](docs/gpt-live.md). Native captions are kept separate from verified playback and callback confirmation.

A working implementation of the English voice-agent MVP: React dashboard, FastAPI session engine, Pipecat/Silero audio pipeline, and one PydanticAI tool loop. Hosted Qwen voice uses Frankfurt conversation with Singapore streaming ASR/TTS and transcript business decisions; the separate Whisper/Chatterbox GPU worker remains a legacy alternative.

**Offline tests, provider probes and physical microphone/listening acceptance are separate evidence.** Real Singapore ASR/TTS probes succeeded with synthetic English speech; browser audio quality, acoustic latency and telephone behavior require their own checks. Sample mode is a deterministic text exercise. It does not use a microphone, claim to run an LLM, synthesize fake speech, or report invented emotion scores.

Follow [Qwen Frankfurt/Singapore configuration and live verification](docs/qwen-eu.md) for the current hosted voice path. **No GPU is required.** The verified Frankfurt workspace uses **Global** inference scope, as approved by the operator; this is not an EU-only deployment. Singapore receives audio for streaming recognition and text for synthesis/business decisions.

## Monorepo development

For the standalone Sesame CSM-1B voice/latency evaluation, see the [prepared audition](experiments/csm-audition/README.md). It is isolated from the live application; no GPU rental or model inference is performed by preparation.

Cadence's runnable components live under `apps/`. Root npm workspaces manage the dashboard; the uv workspace manages the Python 3.12 agent. The Python 3.11 GPU worker keeps its own dependency lock and image. [Monorepo guide](docs/monorepo.md) describes shared tooling, commands, cache behavior and repo-owned agent skills.

With [Task](https://taskfile.dev/) v3 installed, run `task setup`, `task check`, or `task dev`. The existing `scripts/` entry points remain compatible; their implementations now live in `tools/`.

## Run the sample locally

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). Node 24 is needed to rebuild the dashboard; the release archive includes its production build.

```bash
cp .env.example .env
bash tools/dev.sh
```

Open **http://localhost:8000**. Select **Start sample session**, then try **Explore services** or **Opening hours**. To exercise the real local callback tool:

1. Send `I would like a callback.`
2. Send `Alex Morgan; alex@example.com; a new website`.
3. Wait for the full confirmation readback, then send `Yes, please`.
4. End the session and select **Generate summary** or **Export session**.

This saves a sample callback in local SQLite. Nothing is emailed and no phone call is placed. Stop a session before starting another. If the event connection drops, use **Resume** explicitly.

Local automatic sample access is restricted to loopback connections. To access a Docker-hosted sample or another machine, set `VOICE_OPERATOR_TOKEN` to a long random secret and sign in through **Operator access**. Store credentials only in `.env`, which is ignored by Git.

To rebuild the dashboard:

```bash
npm ci
npm run build --workspace @cadence/dashboard
```

For frontend development, run the API with `bash tools/dev.sh`, then run `npm run dev --workspace @cadence/dashboard` in another terminal. Vite proxies the API and WebSockets on port 8000.

## What is implemented

| Area | Behavior |
| --- | --- |
| Session engine | One active browser or phone session; explicit stop, mute, interruption, pause and resume; maximum duration |
| Audio | Separate binary audio and JSON event WebSockets, AudioWorklet capture/playback, PCM resampling, bounded buffers and generation rejection |
| Turn detection | Pipecat/Silero VAD plus Singapore native decision-model judgments for pauses and overlapping speech; bounded fallback and callback guards |
| Speech recognition | Qwen Singapore duplex streaming ASR; legacy worker uses completed-utterance faster-whisper large-v3-turbo |
| Conversation | One PydanticAI `run_stream_events` loop, bounded tools/retries/tokens, cancellation and user-facing text only |
| Speech synthesis | Incremental Qwen Singapore PCM and optional brief, same-voice filler cached in memory; legacy Chatterbox worker retained |
| Business tools | Approved JSON lookups and durable callback requests with server-enforced readback confirmation and idempotency |
| Decisions | Qwen Singapore transcript business judgments; acoustic scores remain null. Legacy Gemini Decisions accepts audio through the worker |
| Dashboard | Live transcript, heard/interrupted text, decisions, tools, timing, estimated costs, summary, history and JSON export |
| Persistence | SQLite sessions, append-only ordered events and immutable completed tool outcomes; restart recovery |
| Phone | Signed inbound route, controlled allowlisted outbound calls, Pipecat Twilio encoding, clear/mark accounting, dashboard monitoring |
| Deployment | Hosted Qwen runs in the app environment; legacy GPU route retains two isolated Python environments and Compose |

There is no model training, vector database, workflow canvas, operator-chat agent or autonomous outbound calling.

## Configure hosted Qwen live voice

Set the Frankfurt conversation and Singapore speech/decision credentials in `.env` using the [Qwen runbook](docs/qwen-eu.md), then set `VOICE_MODE=live`, configure a long random operator token, build the dashboard and run `bash tools/dev.sh`. Open **http://localhost:8000**, sign in through **Operator access**, start a live session and allow the microphone. Use headphones and run only one app process/session. Localhost supplies the browser's required secure context; use HTTPS outside localhost.

The explicit application/provider proof is `tools/qwen_runtime_proof.py`; its documented WAV and evidence arguments are in the runbook. A synthetic input or socket-level proof does not certify physical microphone capture, audible playback or first-audible latency. TTS forwards provider PCM incrementally; native EOF plus rendered sample acknowledgments establish completed phrases. Hosted speech charges are currently excluded from displayed cost estimates.

## Configure legacy GPU voice

Production runs on `surasel` behind its host Caddy: CI builds one image, pushes it to GHCR and deploys that digest over SSH after CI passes on `main`; `bash tools/deploy.sh` triggers it on demand and shows status, logs or rolls back (see [production deployment](deploy/README.md)). For the Ubuntu 22.04 VM / RTX 4090 pilot on Vast.ai, use the [private deployment runbook](deploy/vast-ai/README.md). It includes source bundling, protected environment setup, host checks and SSH-tunneled browser access. Preparing these files does not rent a GPU or authorize paid acceptance work.

The intended pilot host has an NVIDIA GPU. A 24 GB GPU is the plan's starting allocation; this repository has **not** established the minimum VRAM requirement or the resulting latency. Docker needs the NVIDIA Container Toolkit. Chatterbox and Whisper model downloads can take time and disk space.

Generate three independent random values for the operator token, session signing secret and internal worker token:

```bash
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Run that command separately for each secret. Set these fields in `.env`:

```dotenv
VOICE_MODE=live
VOICE_CONVERSATION_PROVIDER=gemini
VOICE_SPEECH_PROVIDER=worker
VOICE_OPERATOR_TOKEN=<operator-secret>
VOICE_SESSION_SECRET=<signing-secret>
VOICE_SPEECH_WORKER_TOKEN=<internal-worker-secret>
GEMINI_API_KEY=<paid-api-key>
VOICE_GPU_HOURLY_USD=<actual-rental-rate>
VOICE_PUBLIC_BASE_URL=https://voice.your-domain.example
VOICE_ALLOWED_ORIGINS=https://voice.your-domain.example
```

Keep the provided model IDs initially. Replace `data/business.json` with your approved business facts before using the agent with real callers. That file currently describes a fictional Northstar Studio in Vienna.

Start the two services:

```bash
docker compose --profile live up --build -d
docker compose logs -f speech
```

The application listens on host loopback port 8000. Put a trusted TLS reverse proxy in front of it. `deploy/Caddyfile` is a minimal example for a Caddy installation on that same host. The worker is internal to Compose, token-protected, and is not exposed publicly. `/health/ready` reports model readiness separately from whether actual paid-provider access has been verified.

Sign in with the operator token. Live sessions are rejected until the worker is warmed and required configuration is present. The browser needs a secure context for microphone access; localhost is suitable for local testing. Start with headphones.

## Run the legacy GPU runtime proof

Do this before accepting the live voice path or enabling telephony. Supply your own 0.5–30 second, 16 kHz mono PCM16 English WAV. Audio is sent only when you explicitly run this command; the command uses the configured paid API.

Run from the repository on the GPU host. The small override exposes the worker to **host loopback only**:

```bash
docker compose -f compose.yaml -f compose.proof.yaml --profile live up -d
uv sync --locked
.venv/bin/python tools/runtime_proof.py \
  --wav /absolute/path/caller.wav \
  --worker http://127.0.0.1:8001 \
  --output evidence/runtime-proof.json \
  --reply-output evidence/reply.wav
```

The script verifies nonempty ASR, a real hosted model response, valid Chatterbox PCM, and a native audio-decision result. It records request timings, reported usage, synthesis real-time factor, model revisions, and sampled device memory. A failing stage yields an explicit failure report and nonzero exit code. Listen to the saved reply. Request timings are **not** a first-audible browser benchmark.

After the proof, remove the override from your normal Compose invocation. Follow `docs/acceptance.md` and the 25 scenarios in `tests/scenarios/english.json`. No p50/p95 target is claimed as achieved by the automated sample tests.

## Why the legacy worker also owns audio decisions

The legacy Gemini/GPU stack has two incompatible SDK constraints:

- PydanticAI 2.76.0 requires `google-genai>=2.30,<3` for its Google provider.
- The native Decisions API requires `google-genai>=3.2`; this worker pins 3.6.1.

The application therefore keeps the PydanticAI-compatible SDK and forwards bounded caller audio to the worker's `/decide` endpoint. That endpoint calls the official native Decisions API and runs independently of the GPU inference queue. This legacy design has two runtime services. There is no generative-model substitute for audio decisions. The Qwen path instead labels transcript business decisions separately and leaves acoustic scores unavailable/null.

Chatterbox also brings Gradio/Starlette constraints, so its Python 3.11 dependencies stay separate from the Python 3.12 application. See `apps/speech/README.md`, its complete dependency lock, and the immutable model/code revisions there.

Legacy audio-decision rubric scores can be fractional weighted values from 0 to 4. The dashboard displays `25 × score` as a 0–100 **rubric value**, not a probability of someone's internal emotional state. Qwen transcript decisions do not populate those acoustic scores. Missing evidence is null. Adaptation starts disabled; enabling it permits only bounded style guidance, and laughter permission never carries to a later turn.

## Interruption and callback guarantees

Every reply has a generation ID. Confirmed floor-taking or the operator interrupt control advances it, immediately sends a clear event, cancels the live agent, and cancels queued speech jobs. A running GPU call may still finish; its result is discarded if its generation is stale.

The browser clears its render queue and rejects stale, duplicate and discontinuous packets. Playback progress comes from rendered audio samples. Complete phrases enter heard history. A partial phrase is marked interrupted without guessing the last word heard.

The callback tool initially stages validated name/contact/reason details. The application supplies the exact readback. A live callback is saved only after that readback has completed playback and the caller gives an explicit supported affirmation on a later turn. Ambiguous confirmations prompt another readback. Sample sessions use completed displayed text instead of claiming audio was heard. A single atomic SQLite transaction commits the request under a stable idempotency key. Interrupting its spoken confirmation does not undo the saved request.

On a dropped connection, the turn is cancelled and audio stops. The dashboard can replay saved JSON events from its last sequence. Audio is never replayed and tools are never rerun by reconnecting.

## Phone tests

Telephony is disabled by default. No Twilio number is purchased by this project. After the browser acceptance gate passes, choose your country/number in Twilio and configure:

```dotenv
VOICE_TELEPHONY_ENABLED=true
VOICE_TWILIO_ACCOUNT_SID=<account-sid>
VOICE_TWILIO_AUTH_TOKEN=<auth-token>
VOICE_TWILIO_NUMBER=<your-E.164-number>
VOICE_TWILIO_ALLOWED_NUMBERS=<first-E.164-test-number>,<second-E.164-test-number>
VOICE_PHONE_MINUTE_USD=<combined-estimated-Voice-and-Media-Streams-rate>
```

The rate is route-specific and must be set before phone routes will accept calls. Configure the number's incoming Voice webhook to `POST https://your-host/telephony/inbound`. `VOICE_PUBLIC_BASE_URL` must match the actual externally signed URL; do not rewrite the route in the proxy.

Use **Advanced settings → Controlled outbound test** in the dashboard to select an allowed number and explicitly confirm a test call. A stable request ID prevents retry duplication. An ambiguous provider result is retained and must be checked in Twilio before dialing again. An active inbound session appears in **Conversations**, where it can be monitored. The browser microphone stays disabled for phone sessions.

Both webhooks and the media handshake validate provider signatures. The media start also requires a one-use session-bound credential and matching account/call/stream format. A mark returned after `clear` never counts as proof that the phrase was heard.

## Cost and data boundaries

Session estimates combine configured GPU time, reported conversation/decision tokens, and the configured phone rate rounded up by minute. Hosted ASR/TTS charges are currently excluded; use zero configured GPU cost for hosted Qwen. The application checks tracked session/project limits before work and while a session runs. These are application guardrails, **not a hard cap on your provider account or rented machine**. Remote requests may finish or be billed after cancellation. Missing provider usage is labeled; speech charges, idle GPU time, number rental, storage, taxes and other host costs must be managed outside this app. Stop a rented GPU host when not testing.

Raw audio is held in bounded memory only. SQLite stores transcripts, callback details, tool facts, usage, decision results and events; treat it as customer data. No audio recording toggle is implemented in this baseline. Runtime-proof WAV files are explicit local test artifacts. API keys and session credentials are excluded from exports. Use the paid provider tier appropriate for your data and the disclosure/retention choices for your actual pilot market.

## Tests and repository map

```bash
bash tools/check.sh
```

The application suite uses real SQLite, real Pipecat/Silero on CPU, PydanticAI's test model, fake speech providers for cancellation scenarios, and mocked network boundaries. It does not download GPU models or make paid requests. One native-SDK serialization test is skipped in the app environment because it correctly has the older Google SDK; the same test is run in the worker's SDK environment.

```text
apps/dashboard/              React UI, audio worklets, protocol and UI state tests
apps/agent/voice_agent/   FastAPI, sessions, PydanticAI, Pipecat, tools, SQLite, Twilio
apps/speech/             Isolated GPU models and native audio decisions
data/business.json           Approved business facts; currently fictional sample data
tests/integration/           State, authentication, protocol, cancellation, API and phone tests
tests/scenarios/english.json 25 live/manual acceptance scenarios
tooling/                    Task definitions and shared TypeScript configuration
tools/                      Developer/operator command implementations
skills/                     Cadence development and live verification skills
scripts/                    Compatibility entry points for earlier commands
tools/runtime_proof.py     Real model/provider proof, explicit pass/fail evidence
docs/acceptance.md           Listening, latency, resilience and telephone gates
docs/protocol.md             WebSocket/audio contract and reconnect behavior
docs/verification.md         Verification evidence and remaining environment gates
```

The project is designed for **one Uvicorn process and one active session**. Multiple workers would split the in-memory session and cancellation state. Keep that limit until measured capacity justifies a separate concurrency design.

## Conversation timing research

See [Sesame application techniques and evidence](docs/sesame-application-research.md) for the public-source findings, adopted streaming/turn-timing techniques, and remaining gaps. This pilot does not reproduce Sesame’s private trained turn-taking system or establish equivalent voice quality.

The hosted browser path uses `decision-model` in Singapore for semantic turn-taking. It receives partial/final text, current assistant speech/question context and timing flags, not PCM or prosody. Brief native backchannel decisions preserve playback; pending question/callback answers are never discarded. See [native turn-taking and filler](docs/qwen-eu.md#native-turn-taking-and-filler).

Set `VOICE_AUDIO_TURN_OBSERVATION=true` to compare bundled local Smart Turn v3.2 CPU endpoint judgments with the existing controller. This records `turn.audio.observation` in session exports and never controls turn timing or interruptions. Audio stays in bounded memory; no new provider or GPU is needed. See [audio decision audition](docs/audio-turn-decisions.md#observation-audition).

The stock “One moment” filler stays off. Occasional contextual acknowledgments use the existing background native decision call to choose a brief, same-voice phrase or silence, with source-generation guards, a cooldown and no consecutive acknowledgments. See [acknowledgment configuration and playback](docs/qwen-eu.md#native-turn-taking-and-filler).
