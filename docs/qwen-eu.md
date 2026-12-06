# Qwen voice: Frankfurt conversation and Singapore speech

Cadence uses the Frankfurt `qwen3.8-flash` conversation model through PydanticAI, Singapore streaming ASR/TTS, and Singapore transcript business decisions. The hosted path requires no GPU or speech-worker container. Pipecat/Silero still owns local audio/VAD frames. PydanticAI remains the only business-tool loop; callback validation, exact readback, explicit confirmation and rendered-audio history remain application responsibilities.

## Regions and credentials

The project's Frankfurt workspace `ws-gxkdzx0d8toq6o3y` was verified in the console as **Global**, and the operator approved this scope. Frankfurt is the access/storage region; Global inference may execute outside Europe. This is not an EU-only deployment. Singapore receives caller audio for recognition, assistant text for synthesis, and caller transcript/context for business decisions. [Region and inference-scope documentation](https://www.alibabacloud.com/help/en/model-studio/germany-frankfurt-global)

Provision each key privately in root `.env` using its matching regional workspace. Do not overwrite an existing `.env`, commit keys or expose them in browser code. The Singapore key provisioned through the Bailian CLI is separate from the Frankfurt key. The application reads its own explicit configuration; it does not silently copy CLI credentials at runtime.

```dotenv
VOICE_MODE=live
VOICE_OPERATOR_TOKEN=<long-random-operator-secret>
# Omit this line to use a generated process-local key, or supply at least 32 random bytes.
VOICE_SESSION_SECRET=<independent-signing-secret>
VOICE_CONVERSATION_PROVIDER=qwen
VOICE_QWEN_WORKSPACE_ID=ws-gxkdzx0d8toq6o3y
VOICE_QWEN_API_KEY=<Frankfurt-workspace-key>
VOICE_QWEN_MODEL=qwen3.8-flash
VOICE_QWEN_INFERENCE_SCOPE=global
VOICE_QWEN_EU_SCOPE_CONFIRMED=false
VOICE_SPEECH_PROVIDER=qwen
VOICE_QWEN_SPEECH_WORKSPACE_ID=ws-dfbouur49ih1jpsj
VOICE_QWEN_SPEECH_API_KEY=<Singapore-workspace-key>
VOICE_QWEN_ASR_MODEL=qwen-audio-3.1-asr-flash-streaming
VOICE_QWEN_TTS_MODEL=qwen-audio-3.1-tts-flash
VOICE_QWEN_TTS_VOICE=Emily_v3.1
VOICE_QWEN_DECISION_MODEL=decision-model
VOICE_DECISION_ADAPTATION=false
VOICE_GPU_HOURLY_USD=0
VOICE_TELEPHONY_ENABLED=false
```

`VOICE_QWEN_INFERENCE_SCOPE=eu` remains available for an independently confirmed EU workspace; that setting also requires `VOICE_QWEN_EU_SCOPE_CONFIRMED=true`. Setting a flag does not change Alibaba's workspace scope. The older `tools/qwen_eu_check.py` is specifically an EU-filtered metadata check and is not the acceptance command for the Global/Singapore setup.

## Run the live browser flow locally

From the repository root, build the dashboard and start exactly one application process:

```bash
uv sync --locked
npm ci
npm run build --workspace @cadence/dashboard
bash tools/dev.sh
```

Open **http://localhost:8000**, sign in through **Operator access** with `VOICE_OPERATOR_TOKEN`, then start a live browser session and allow microphone access. Use headphones. Browser microphone access requires localhost or HTTPS; configure exact `VOICE_ALLOWED_ORIGINS` when changing the origin. Do not start a second application process or a second concurrent session.

Speak an English business question and wait for the returned spoken answer. Microphone PCM streams to Singapore while the caller speaks. At the VAD endpoint, the final transcript enters the Frankfurt conversation/tool loop. Text phrases enter Singapore TTS, whose native binary PCM response is returned through Cadence's generation-tagged audio packets to the playback AudioWorklet.

Synthesis forwards native provider PCM incrementally before the phrase finishes. The ready event has an unknown sample total until native EOF supplies the final total; only actual rendered completion can certify heard history. Only the last 20-ms packet is reserved to carry EOF. Each synthesis request accepts at most 500 characters and 30 seconds of PCM. Provider streaming is not a claim of zero buffering or certified first-audible latency. Interruptions advance the generation before cancellation; old-generation audio is rejected. Resume after a disconnected or paused session explicitly.

`/health/ready` checks configuration readiness. It does not prove credential validity, provider access, sound quality or latency. A real turn or the explicit proof below verifies provider access.

## Decision evidence

Singapore `decision-model` receives **text transcripts and business context**, and returns typed business judgments with native probabilities/confidence. It does not receive raw caller audio and does not observe acoustic frustration, excitement or laughter. Acoustic fields remain unavailable/null; business classifications must not be relabeled as acoustic emotion. Automatic delivery adaptation remains disabled. [Decision-model protocol and inputs](https://www.alibabacloud.com/help/en/model-studio/decision-model-api)

Decision failure or timeout does not block a spoken reply. The application records the source turn and an unavailable result. A classification never replaces callback validation, exact completed readback or explicit caller confirmation.

## Verification and limits

Real Singapore provider probes succeeded with `qwen-audio-3.1-asr-flash-streaming` and `qwen-audio-3.1-tts-flash` using the English `Emily_v3.1` voice. The probe input was generated speech, not a physical microphone recording. Those checks do not establish browser capture/playback, listening quality or telephone behavior. [ASR protocol](https://www.alibabacloud.com/help/en/model-studio/qwen-audio-asr-streaming-websocket-api), [TTS protocol](https://www.alibabacloud.com/help/en/model-studio/qwen-audio-tts-websocket-api), [voice list](https://www.alibabacloud.com/help/en/model-studio/qwen-audio-tts-voice-list)

With the live app running and no active session, explicitly exercise its real HTTP/event/audio WebSocket path with a permitted English 16 kHz mono PCM16 WAV:

```bash
.venv/bin/python tools/qwen_runtime_proof.py \
  --wav /absolute/path/caller.wav \
  --output evidence/qwen-runtime-proof.json \
  --reply-output evidence/qwen-reply.wav
```

The command sends the supplied audio to Singapore and uses paid providers. Add `--synthetic-input` if the WAV was generated, so evidence labels it correctly. `--base-url` defaults to `http://127.0.0.1:8000`. Saved assistant audio is optional. The script verifies the application/provider transport path; receiving packets is not proof of physical microphone capture or audible browser playback. Do not fabricate heard acknowledgments from socket receipt. Follow the real microphone, listening, interruption, callback and resilience gates in [acceptance.md](acceptance.md), and retain actual results in [verification.md](verification.md).

Tracked conversation/decision cost estimates currently **exclude hosted ASR/TTS charges**. The application cost controls are not an invoice-level spending cap. Reconcile speech charges against Alibaba billing and configure provider-side spending controls before a sustained pilot. No latency percentile, acoustic quality target or telephone gate is certified by provider probes or offline tests.

## Legacy GPU route

The independent Whisper/Chatterbox worker remains available for `VOICE_SPEECH_PROVIDER=worker` with the legacy Gemini conversation/native audio-decision configuration. Its [Vast.ai runbook](../deploy/vast-ai/README.md), warmed CUDA requirement and `tools/runtime_proof.py` apply to that route. They are not required for hosted Qwen voice. No GPU rental, deployment or telephone call is implied by the Qwen setup.

## Native turn-taking and filler

`VOICE_CONTEXT_AWARE_TURN_TAKING=true` enables a native Singapore `decision-model` path for the hosted browser. Its separate `overlap_intent` choice distinguishes backchannel/interruption/unclear; `turn_complete` is native P(yes). The model receives the current transcript, assistant statement/question, question/callback flags and speech duration. It does not receive PCM, vocal emotion or prosody. Existing callback readback details are removed from assistant context; the caller's own transcript is still sent to Singapore.

VAD marks audio boundaries. A tentative overlap keeps playing until the native model confirms interruption, or bounded sustained speech yields conservatively. Native high-probability backchannels are accepted only after final transcription and never while a question/callback response is pending. Every decision is tied to its capture generation and transcript revision. Slow/stale results cannot cancel a newer turn. Partial endpoint input drops ASR-guessed terminal punctuation before asking the model about linguistic completeness.

Defaults: `VOICE_TURN_DECISION_DEADLINE_SECONDS=1.2`, `VOICE_INTERRUPTION_DECISION_SECONDS=1.2`, `VOICE_UNFINISHED_TURN_WAIT_SECONDS=0.8`. Native completion commits at P(yes) >= 0.9; marginal/unavailable evidence holds an endpoint briefly, then releases it; sustained caller speech can trigger a conservative interruption without claiming the model chose it. This trades network latency against avoiding false interruptions. Text-only decisions do not reproduce Sesame's acoustic timing model.

Automatic stock filler is disabled by default (`VOICE_RESPONSE_FILLER_ENABLED=false`). Cadence allows silence while preparing its answer; the stock hold message is neither warmed nor scheduled. The conversation prompt already discourages invented conversational fillers.

With `VOICE_RESPONSE_ACKNOWLEDGMENTS_ENABLED=true` (default), the existing background transcript decision adds one typed acknowledgment choice. It can select silence, a correction/clarification acknowledgment (“Ah, right.”), substantive details (“Got it.”), or a noncritical practical situation (“I see.”). These are semantic choices, not word-list matches or random phrases. The model is instructed to choose silence for ordinary questions, yes/no answers, greetings, stop requests, callbacks, handoff and distress. The native confidence and selected probability must both be at least 0.85; malformed/missing advice remains silent. This adds no separate RPC, but the additional question can increase the background decision call's processing time. No decision result is awaited by the conversation model or answer generation.

The same configured voice prepares these three approved phrases once per process in bounded memory, accepting only valid 24 kHz mono PCM16 clips of at most 1.5 seconds. No caller audio is cached. Unready/failed clips mean silence. An eligible current-turn result may schedule a phrase no earlier than `VOICE_RESPONSE_ACKNOWLEDGMENT_DELAY_SECONDS=1.0` after answer preparation starts. Acknowledgments have a `VOICE_RESPONSE_ACKNOWLEDGMENT_COOLDOWN_SECONDS=45`, cannot occur on consecutive turns, and cannot repeat the most recently used acknowledgment choice. Silence remains the usual result. Pending callbacks and explicit human requests are also guarded in the application independently of the model.

Pending acknowledgment cancels when answer audio is ready or the caller takes the floor; an already started clip finishes in FIFO order before answer audio, while a confirmed interruption clears both through the existing generation gate. Acknowledgments reuse `filler.started/completed` with `purpose=contextual_acknowledgment`, but remain separate from answer history, response latency and callback readback. `acknowledgment.selected` records choice, source turn and native selected probability. There is no promise of reduced end-to-end latency: the short spoken clip itself occupies playback time. Setting the stock filler flag true takes precedence and disables contextual acknowledgment scheduling.

The 2026-11-27 synthetic Chromium trial used real configured providers: the ordinary services question selected silence, “mm-hmm” preserved agent playback, and “Wait, I meant website maintenance” selected “Ah, right.” Its 1.28-second clip completed browser rendering before substantive answer rendering. The original “Thanks, that helps” candidate measured 1.76 seconds and was rejected, so the approved clarification phrase was shortened rather than truncating audio. See [browser evidence](../evidence/context-acknowledgments-browser.json). This verifies transport and the tested semantic choices, not human prosody or physical speaker audibility.

Explicitly opting in with `VOICE_RESPONSE_FILLER_ENABLED=true` retains the earlier “One moment.” behavior: it uses the configured Qwen voice, caching at most 1.5 seconds in memory. A slow accepted request may play it after `VOICE_RESPONSE_FILLER_DELAY_SECONDS=0.7`, at most once per turn and once per `VOICE_RESPONSE_FILLER_COOLDOWN_SECONDS=20`. Pending filler cancels when answer audio arrives; an already started brief filler finishes in FIFO order before the answer to prevent mixing/cutoff. A caller interruption clears it with the ordinary generation gate. Callback readbacks and stop requests suppress filler. No caller recording is cached.

Filler has separate events/metrics and never enters answer history, completion/readback authorization or substantive first-answer latency. The displayed response timing includes native endpoint waiting; `endpoint_wait_ms` reports that part separately. Business classification and semantic turn decisions use separate question sets on the existing decision provider; PydanticAI remains the only business-tool loop.

### Decision-call latency optimization

Turn question set `turn-taking-transcript-v2` asks only `turn_complete` for endpoints or only `overlap_intent` for overlapping speech. The unused answer stays null; native probabilities and callback authorization rules are unchanged. This roughly halves prompt tokens. The measured warm provider round trip remains about 0.54 seconds, so payload reduction alone is not a large latency gain.

The shared decision client retains idle connections for 60 seconds instead of HTTPX's five-second default. Session creation also starts a bounded, cancellable HEAD request on the same endpoint to prepare the transport without an inference payload. This is optional and nonblocking: HTTP 400/405 is merely a transport response, never evidence of model readiness; failure does not block real model calls. It is not a documented provider health endpoint and may provide no benefit if the gateway closes the connection. One session-start attempt is made, with no retries.

A bounded endpoint prediction may start after 160 ms of quiet PCM while VAD is still waiting. It cannot commit a turn or start business tools/speech before the confirmed VAD stop. There is at most one speculative request per quiet gap and two per capture. Changed words, voiced audio, generation, or relevant question/callback context invalidate reuse. A fresh follow-up uses the newest ASR text, and an in-flight request is coalesced rather than immediately opening a competing cold connection. Bounded invalid predictions can finish to retain the connection; stop/reset cancels owned work.

A strong matching provisional backchannel decision can be reused only after final ASR. A new question/callback guard forces reconsideration. Incomplete/uncertain turns retain a 1.6-second window after VAD stop with the default `2 × VOICE_UNFINISHED_TURN_WAIT_SECONDS`; earlier inference cannot shorten that pause window. Backchannels no longer overwrite the substantive answer's timing origin.

[Provider measurements](../evidence/decision-latency-probe.json) and [browser comparison](../evidence/decision-latency-browser-e2e.json) contain the actual timings and limitations. Exact-match reuse was exercised offline but was not observed in the final browser fixtures because their ASR text changed during inference. Extra speculation can add provider attempts; no claim is made that every utterance uses fewer model requests. Reported usage covers returned provider tokens; cancelled inference may have unreported usage.
