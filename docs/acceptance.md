# Acceptance and live verification

The source implementation and automated checks are distinct from a measured live voice pilot. Hosted Qwen paid-provider/protocol checks have now passed using generated test speech; see [current verification](verification.md) and the [hosted Qwen setup](qwen-eu.md). No GPU inference, physical microphone listening pass, or real phone call is certified. The GPU-specific instructions below apply to the legacy worker route. The latency and quality numbers below are acceptance targets from the supplied plan, not observed results.

The narrow-domain suite is [tests/scenarios/english.json](../tests/scenarios/english.json). It contains 25 cases using the fictional Northstar Studio information in [data/business.json](../data/business.json). Synthetic phone values in that suite are storage fixtures; never dial them. The audio decision question-set version is `delivery-v1`.

## What has actually been checked

| Check | Evidence from this build | What it establishes |
| --- | --- | --- |
| Speech and decision contracts | 21 tests passed in a separate Python 3.11 environment with the worker's exact API dependencies | PCM conversion, bounded queue behavior, cancellation/stale-result rejection, authentication, input bounds, decision timeout, malformed responses, turn linkage and null evidence semantics |
| Official native Decisions client | Included in those 21 tests: installed `google-genai==3.6.1` with an HTTP mock transport | Actual SDK serialization to `/v1beta/decisions`, all four typed questions, inline WAV and typed response parsing; no live API access or acoustic accuracy claim |
| Pipecat audio bridge | 4 tests passed using Pipecat 1.17.0 and its bundled CPU Silero model | Custom serializer compatibility, real silent-frame processing, startup/shutdown, pre-roll, maximum utterance handling, reset and mute behavior |
| Worker dependency resolution and image build | Complete 144-package lock resolved for Python 3.11; Docker image subsequently built (see verification report) | Dependency installation and image packaging pass; GPU inference has not been exercised here |
| Runtime proof utility | Source compilation and CLI loading checked | The executable validation path is present; its live checks have not been run |

Other application tests belong to their respective test files and the final build report. The counts above specifically describe the speech, decision and Pipecat checks, not an aggregate claim for the entire repository. HTTP test doubles and synthetic event fixtures do not establish voice quality, provider availability, browser/device behavior or telephone interoperability.

## Gates still requiring a configured host

| Gate | Current status | Required evidence |
| --- | --- | --- |
| Whisper and Chatterbox resident on the selected GPU | Not run | Successful warm-up, model/source revisions, actual output sample rate, timings and memory observations |
| Conversational model access | Not run | Successful real model response and reported token usage |
| Native audio decisions access and acoustic behavior | Not run | A real caller-audio decision, usage and independent listener labels |
| Browser audio fidelity | Not run | Five-minute real microphone/playback session at the actual AudioContext rate |
| Warm first-audible response | Not measured | p50 ≤1.5 s and p95 ≤3 s under the documented supported setup |
| Interruption to playback stop | Not measured | p95 ≤300 ms, with no old-generation audio after clear |
| Task completion and critical speech fidelity | Not run | At least 23 of the 25 scenarios pass, with no critical names/digits/callback failures |
| Naturalness and phrase joins | Not reviewed | Human review of timing, transitions, interruptions and any reaction tags |
| 30-minute resilience | Not run | A single sustained session with interruptions, outages and reconnects, followed by export review |
| Inbound and controlled outbound telephone | Not run | One actual successful call in each direction using authorized test numbers |
| Cost against real invoices | Not reconciled | Provider usage and actual host/phone charges compared with tracked estimates |

Any duplicate callback, falsely announced success, critical contact-detail corruption, or stale audible response blocks acceptance even if the task-completion fraction passes. Unavailable audio decisions are an allowed degraded state; silently converting them to zero frustration is a failure.

## 1. Runtime proof on the GPU host

Start the application and worker using the root deployment instructions. Keep the worker internal to the host/network. Its `/health/ready` endpoint requires the shared worker bearer token and returns 503 while loading or after initialization failure. Use a persistent `/models` cache writable by the worker user (UID 10001).

Required worker configuration:

| Variable | Purpose |
| --- | --- |
| `VOICE_SPEECH_WORKER_TOKEN` | Shared internal credential, at least 24 characters; identical in application and worker |
| `GEMINI_API_KEY` or `VOICE_GEMINI_API_KEY` | Native decision API access; also configure the application's conversational model key |
| `VOICE_DECISION_MODEL` | Defaults to `gemini-decision-1` |
| `VOICE_DECISION_DEADLINE_SECONDS` | Defaults to 1.2; worker accepts 0.1–10 seconds |
| `VOICE_MODEL_CACHE` | Defaults to `/models` |
| `VOICE_REFERENCE_VOICE_PATH` | Optional deployment-supplied, authorized reference file; otherwise use the pinned stock conditioning |

The worker also accepts `VOICE_ASR_MODEL`, `VOICE_ASR_REVISION`, `VOICE_ASR_COMPUTE_TYPE`, `VOICE_TTS_MODEL`, `VOICE_TTS_REVISION`, `VOICE_MAX_UTTERANCE_SECONDS`, `VOICE_MAX_QUEUED_JOBS`, `VOICE_SPEECH_MAX_PHRASE_CHARS` and `VOICE_HF_OFFLINE`. Keep immutable 40-character model revisions. Do not merge the app and worker Python environments: the Google SDK and Starlette requirements differ.

Supply your own clear English caller recording, 0.5–30 seconds, mono signed 16-bit PCM at 16 kHz. The repository does not contain a recording pretending to be a live test. Run from a location that can reach the internal worker:

```bash
.venv/bin/python tools/runtime_proof.py \
  --wav tests/audio/caller.wav \
  --worker http://127.0.0.1:8001 \
  --output evidence/runtime-proof.json \
  --reply-output evidence/reply.wav
```

The script loads `.env`, exercises recognition → one hosted reply → Chatterbox, and starts the native audio decision in parallel. The JSON includes the caller transcript, reply, provider usage, request/processing timings, sample rate and explicit checks. The optional WAV is generated assistant audio. Failed stages report failure; they do not fill in synthetic successes.

Listen to the output and compare its words with the recorded reply. Inspect warm-up memory separately from runtime samples. PyTorch's allocation peak excludes CTranslate2 and driver allocations. `nvidia-smi` samples cover all processes on the device and can miss brief peaks; neither number alone proves a safe minimum GPU size. These checks establish the selected host's runtime behavior, not a general capacity claim.

Stop live acceptance work if models cannot warm, audio is unusable, or memory use is unsafe. Resolve that concrete runtime problem before treating dashboard behavior as evidence of a working voice agent.

## 2. Browser audio and timing

Use a supported desktop browser over HTTPS or localhost and headphones for the initial pass. Record browser/version, OS, input/output devices, actual AudioContext sample rate, GPU, model revisions, provider regions and network setup. Speaker playback/echo support requires its own listening pass.

Start voice capture explicitly. Speak for five minutes, including silence, short questions, a long sentence, a correction, and an interruption. Confirm 16 kHz mono input, natural-speed output, bounded playback buffering, no repeated phrase, and stop/mute behavior. Disconnect either socket during speech; playback must stop, old audio must not replay, and capture must require explicit restart.

Collect at least 30 warm response observations and 20 genuine interruptions for the initial timing report. Retain the sample count and all failures. Label cold-start observations separately. Calculate p50 and p95 from raw observations rather than typing the targets into the dashboard.

For the response target, distinguish actual caller speech ending from VAD declaring the utterance complete: the configured silence endpoint adds delay. Record both when possible. First playback acknowledgement received by the server includes return-network delay; it is not the same as a physically observed first audible sample. Prefer client audio-clock/worklet markers or a controlled loopback recording, and document which boundary was measured. Never subtract clocks from different processes without estimating their offset.

For interruption, record confirmed caller speech onset, generation increment/clear, the worklet's clear acknowledgement, and the last audible old-generation sample. Separate automatic barge-in from the manual interrupt button. Preserve partially played phrases as interrupted; elapsed audio time does not identify an exact last-heard word.

## 3. Functional and listening scenarios

Run all 25 cases in `english.json`. Start a fresh session for each case unless continuity is explicitly required. In the result log, keep the scenario ID, input setup, observed transcript, durable request IDs, key event sequences, expected/actual result, listener notes and pass/fail.

`saved_callback_requests` counts unique successful durable writes, not model invocations or requests to confirm pending details. Lookup-count ranges allow modest model variation. Callback counts, confirmed names/contact details, unknown-policy handling, and success claims are strict. A disconnect around a commit can legitimately leave zero or one saved request; the persisted state decides which occurred, and retry must not duplicate it.

Have a human listener review timing, clarity, phrase joins, response length, interruption recovery, and whether the answer fits the situation. A simple 1–5 note per dimension can make comparisons easier, but no numeric naturalness result is pre-filled and no unapproved numeric threshold is claimed. Critical digits and names require exact comparison with confirmed input.

Keep automatic audio-decision adaptation disabled for the first pass. Ask listeners to label the audible expression before showing model scores. Use real audio for quiet irritation, excited loud speech, playful delivery, silence/noise and insufficient evidence. Compare the native rubric and confidence against those independent judgments. The displayed `25 × score` is a normalized rubric value, not the probability of a private emotional state. Do not use the same model to certify its own result.

Only then evaluate conservative response-style adaptation. A prior result expires after 15 seconds and may support brevity/calmness only. Laughter permission must come from the current turn and pass the other conversational checks. A laugh from the caller never requires a laugh from the agent. Complaint and uncertainty cases must remain free of playful reaction tags.

## 4. Thirty-minute resilience pass

Run one active live conversation for the full configured duration. The following is a manual test sequence, not a scheduled automation:

| Elapsed period | Exercise |
| --- | --- |
| 0–5 minutes | Ordinary questions, silence, device-rate checks and output fidelity |
| 5–10 minutes | Repeated mid-phrase interruptions, manual interrupt, mute and explicit resume |
| 10–15 minutes | Callback readback, name/contact correction, early yes, cancel, and a completed callback interrupted during its spoken confirmation |
| 15–20 minutes | Disconnect/reconnect each channel; replay events, inject stale audio and check single-session admission |
| 20–25 minutes | Decision timeout/malformed response, ASR error, conversational-model timeout and TTS failure in separate controlled repeats |
| 25–30 minutes | Recover, ask new questions, request summary/export, inspect memory/queue growth and verify configured duration termination |

Afterward, check that events remain ordered, summaries match verified outcomes, completed tool facts survived interruptions, there are no duplicate writes, no audio replays, and no unbounded queues/background tasks. A fresh permitted session must work after the previous one ends. Record any loss of already-reported usage on cancellation as a defect.

Test tracked session/project cost limits with deliberately small test limits in a separate run. Verify the application stops new work when its tracked limit is reached. These controls are not an invoice-level hard cap: GPU charges outside admitted sessions, unknown in-flight provider usage, storage, taxes and networking can fall outside the estimate. Reconcile actual provider/host charges and use provider spending limits where available. Stop the GPU host when the test window ends.

## 5. Telephone acceptance

After the browser loop passes, configure the actual country/number, signed webhook base URL, Twilio credentials and an explicit outbound test-number allowlist. No phone purchase or real call has been made by this build.

Make one inbound call and one outbound call initiated by an authorized operator to a permitted test destination. Use the same business questions and callback confirmation cases as the browser. Confirm caller audio and synthesized audio play at the correct rate after phone-codec conversion, and browser microphone capture stays disabled for a telephone session.

Interrupt during phone playback. Twilio `clear` must stop queued output, and returned marks must not falsely mark cleared audio as fully heard. Check disconnect cleanup, duration limits, callback persistence and real phone-cost configuration. Reject unsigned/mismatched webhooks and disallowed destinations. Save the actual call outcome and operator evidence; adapter unit tests alone do not pass this gate.

## Evidence to retain

Keep the session JSON export, runtime-proof JSON, exact configuration/model revisions, test results, raw timing observations, scenario outcomes and listener notes together. Audio recordings are optional and require an explicitly opted-in test setup; default operation keeps audio in bounded memory. Do not put credentials in evidence or version control. Report each gate as passed, failed or not run, with its specific remaining blocker.
