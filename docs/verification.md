# Build verification — 27 November 2026

## Panel business knowledge and agent settings — 2026-12-03

Configuration now provides operator-authenticated text/Markdown/JSON upload, paste/edit/remove controls, an editable conversation prompt and an English/Farsi selector. Settings are revision-checked, persist in the existing SQLite database, and apply to new sessions without restart. Active sessions block edits server-side. Panel documents replace the starter facts and use the existing business lookup; the same prompt/language reach Live and the business backend. Full document snapshots are not duplicated in completed-tool history.

Browser checks used a clearly labeled synthetic bicycle-service document: upload, prompt edit, English save/reload, paste/remove, Farsi save, next-session configuration, HTTP 409 during an active local sample session, and a 390px mobile layout without horizontal overflow. Test documents were removed and the default prompt/Farsi restored afterward. No paid inference or real callback was performed for this panel check. Provider prompt/context contracts, restart persistence and stale/invalid writes were covered by labeled offline tests.

`bash tools/check.sh`: 279 backend tests passed, one expected skip; 27 dashboard tests passed; Ruff, clean npm install and production build passed. The browser check exposed two textarea-label lookup problems; explicit labels fixed them, and the UI was rebuilt and browser checks repeated. No dependency or lockfile changes were required. See [panel configuration](agent-configuration.md) for supported formats and limits.

## Farsi and business grounding — 2026-12-03

The local deployment now uses `VOICE_LANGUAGE=fa` in both GPT-Live and the Frankfurt business backend. Live receives the business identity at creation, and each delegated request reads the configured source through the existing business tool before model execution. Complete caption groups replace the old fragment-limited context; connection namespaces prevent resumed captions colliding. Farsi callback readbacks retain exact rendered-audio confirmation requirements. The Qwen streaming comparison is unavailable in Farsi because its configured ASR does not document Persian support.

[Real browser evidence with synthetic microphone input](../evidence/farsi-business-grounding-browser.json) verifies a Farsi services question and an English consultation-pricing follow-up both receiving Farsi replies. Two real backend requests each read the approved overview. Services and the free 20-minute introductory conversation matched the configured source, with no application errors and clean closure. This does not prove physical speaker audibility, human prosody quality or live callback acceptance.

The configured source is still the fictional `data/business.json` Northstar sample; no approved replacement business document was provided. Engineering Markdown and external links are not automatically ingested. Source identity and sample status are visible in session metadata/UI.

`bash tools/check.sh`: 275 backend tests passed, one expected skip; 27 dashboard tests passed; Ruff, clean npm install and production build passed. No dependency or lockfile changes were required.

This is an implementation and offline/in-browser verification report. It is not a certificate that the live model, latency, acoustic-quality or telephone acceptance gates have passed.

## Current hosted voice path — 27 November 2026

The operator approved Frankfurt **Global** conversation inference and Singapore speech/decision inference. This supersedes the EU-only restriction and blocked state in the historical sections below. Existing Frankfurt workspace scope was inspected in the authenticated console and confirmed Global. Regional API metadata was queried with its own key. Singapore credentials remain server-only in protected `.env`; no GPU worker is needed for this path.

Implemented microphone PCM streaming to `qwen-audio-3.1-asr-flash-streaming`, Frankfurt `qwen3.8-flash` under PydanticAI, and Singapore `qwen-audio-3.1-tts-flash` with `Emily_v3.1`. Provider TTS streams PCM into one bounded phrase buffer before browser delivery, preserving exact rendered-sample acknowledgment and interruption contracts. Singapore `decision-model` evaluates transcript intent/clarification/human requests; acoustic evidence and frustration stay null.

`tools/qwen_runtime_proof.py` passed against the live localhost app with generated test speech. Its actual WebSockets/PCM protocol, Pipecat Silero endpointing, real ASR, business tool, Frankfurt reply and two synthesized phrases all succeeded. The transcript was “Hello, what are your opening hours?” The reply correctly reported fictional Northstar Studio weekday hours and weekend closure. Returned audio contained 220,080 samples at 24 kHz (9.17 seconds). The decision reported business-information intent. Total proof elapsed time was 23.06 seconds; this is not a first-audible latency measure. The proof sent no fabricated heard acknowledgments. Evidence: `evidence/qwen-runtime-proof.json`; optional generated reply `/tmp/cadence-qwen-reply.wav`.

`task check` passed: **127 backend tests, 1 intentional skip; 16 frontend tests; Ruff, TypeScript and production build passed**. Additional transport/capture tests cover live ASR input before endpointing, partial capture reset, generation/pause/mute stale-transcript rejection, provider cancellation, malformed decisions and PCM output. These fakes do not substitute for real-provider evidence.

Browser E2E subsequently passed in full Chromium 159.0.8154.6 with a 48 kHz generated microphone WAV. The actual getUserMedia/capture AudioWorklet → ASR → Frankfurt model/business tool → TTS → playback AudioWorklet path completed. Two completed phrase acknowledgments came from rendered browser audio; the dashboard displayed Played. Mute and stop passed with no provider errors. The looping test WAV began a second turn, which mute/stop deliberately interrupted. The first headless-shell attempt failed with NotSupportedError and is not counted as passing; full Chromium with standard 48 kHz input resolved the test harness issue. Evidence: `evidence/qwen-browser-e2e.json`, `output/playwright/qwen-browser-session.json`, and `output/playwright/qwen-browser-e2e.png`.

One observed server end-of-speech → browser acknowledgment proxy was **6.86 seconds**. This is above the original warm-response target; no p50/p95 or acoustic first-audible target is claimed. The browser console also reported a blocked data-URL font under CSP; provider/application event errors were absent and capture/playback succeeded.

Physical microphone input, human listening, latency percentiles, callback live acceptance and telephony remain separate acceptance gates. Hosted ASR/TTS charges are explicitly excluded from tracked cost estimates. No infrastructure was rented.

## Historical Qwen Frankfurt conversation integration — 27 November 2026

The requested **full Qwen streaming speech switch remains incomplete**. Implemented the Frankfurt streaming conversation provider with the supplied `ws-gxkdzx0d8toq6o3y.eu-central-1.maas.aliyuncs.com` workspace, while preserving PydanticAI's business-tool ownership. Qwen is the default conversation provider; Gemini requires explicit selection. There is no automatic model/provider/region fallback. The non-secret workspace configuration was added to the existing `.env` without replacing existing values; its permissions are now 0600. No regional key or workspace EU-scope confirmation was supplied.

Qwen's endpoint is derived from a validated Frankfurt workspace ID. It requires a key plus explicit operator confirmation that the workspace uses **EU**, not **Global**, inference scope. The hostname alone does not establish residency. Gemini audio decisions return unavailable/null on this path without forwarding any audio. Live voice admission remains blocked because European Qwen ASR/TTS availability and adapters are not established; the old GPU speech client is not silently used as a replacement. The earlier GPU/Gemini runtime-proof command now refuses the Qwen configuration before any provider or audio request.

| Check | Observed result |
| --- | --- |
| Full `task check` | **108 backend tests passed, 1 intentional skip**, 7.46 seconds; **16 frontend tests passed**; lint, TypeScript and production build passed |
| Qwen-specific contracts | Six tests cover Frankfurt URL construction, redacted secrets, EU-scope gate, actual installed SDK streaming serialization with a business-tool round trip and usage accounting against HTTP mocks, native model-list parsing/EU filtering, disabled external audio decisions and blocked voice admission |
| Dependency environment | PydanticAI remains 2.76.0; enabled its `openai` extra. Added locked `regex==2026.11.25` and `tiktoken==0.14.0`; existing external Python versions unchanged; worker lock/environment unchanged |
| Availability checker | `tools/qwen_eu_check.py` reports blocked before network access because credentials/scope confirmation are missing. No actual workspace model list was retrieved |
| Legacy proof guard | Invoked with Qwen configuration and a nonexistent WAV; refused explicitly before attempting to read/send audio or call Gemini |
| Application image | `docker compose build app` passed with the new provider extra and dashboard; no container was started |

The metadata checker uses the official native `/api/v1/models` response (`output.models[*].model`) with `service_site=european-union`; it does not assume an OpenAI-style model list. That filter checks model deployment support, not the configured workspace's scope. Public ASR/TTS speech region documentation does not currently list Frankfurt for the selected streaming models. Account-specific availability and an EU-scope confirmation are required before implementing/enabling that voice path. See `docs/qwen-eu.md` for current setup and primary references.

No Qwen provider inference, caller-audio transmission, real microphone conversation, region fallback or rental was performed. The SDK contracts use mocked HTTP and are not proof of a genuine Qwen answer. EU speech availability/integration and live acceptance remain open.

## Live microphone investigation — 27 November 2026

The existing live browser path already uses getUserMedia → AudioWorklet PCM16/16 kHz → authenticated audio WebSocket → Pipecat/VAD → the agent turn, with synthesized PCM returned to the playback worklet. Sample mode intentionally does not capture audio. No alternate provider or speech backend was substituted in this investigation.

Fixed a microphone permission race: a pending getUserMedia result could start capture after pause/disconnect, or leak tracks when the audio context had already closed. Capture requests are now invalidated synchronously by pause/close/mute, and stale permission results stop their tracks instead of attaching to the session. Reproduced both failures before applying the fix.

Frontend checks: **16 passed**, including three new tests with explicitly labeled Web Audio/device substitutes. They verify captured nonzero PCM packet sequence/offsets, returned audio forwarding to playback, capture stopping after pause, and late permission cleanup after pause/close. TypeScript, production build and Python lint passed. These checks do not establish physical microphone capture, provider audio quality or acoustic timing.

An explicitly initiated real conversation probe through the existing PydanticAI business-tool loop failed with **ModelAuthenticationError (HTTP 400)** for the configured `gemini-3.5-flash-lite` provider. No genuine answer was received. Safe failure evidence is in ignored `evidence/conversation-probe.json`; provider exception bodies and credentials were excluded. No raw audio was sent by this probe. A working provider credential/access configuration and warmed GPU speech worker are still required. No rental, real microphone/listening pass, or successful end-to-end spoken reply was performed.

## Vast.ai deployment preparation — 27 November 2026

Prepared `deploy/vast-ai/README.md`, a localhost-only live Compose override and blank environment template for the official Ubuntu 22.04 VM / single RTX 4090 pilot. Added `tools/vast_bundle.py`, `tools/vast_env.py`, `tools/vast_preflight.sh` and matching `task vast:*` entries. Existing `.env`, model pins and runtime business behavior were preserved.

| Check | Observed result |
| --- | --- |
| Offline lint/tests | `task lint` passed; `task test`: **102 backend tests passed, 1 intentional skip**, 6.37 seconds; **13 frontend tests passed** |
| Preparation security checks | Environment file generated with mode 0600 and distinct secrets, provider key not inherited, overwrite refused; source bundle omits credential files, runtime data, recordings, dependencies and symlinks |
| Fresh bundle extraction | Both monorepo Dockerfile paths resolve; Compose validates with dummy credentials; required credential omission rejects configuration |
| Deployment configuration | Live mode, localhost origins, disabled telephony/adaptation, app bound to loopback, worker internal; optional proof port also bound to loopback; app depends on worker health |
| Tool/load checks | Shell syntax, Task discovery, runtime Compose wait options and runbook local links checked; environment helper refused the existing workspace `.env` |

No rental, account change, SSH connection, image pull/build, model download, provider request, GPU workload or telephone call was performed for this preparation. The prepared bundle contains source, not prebuilt images or secrets. The 102-test count includes two new offline preparation tests and does not include any live VM evidence. Target host preflight, CUDA passthrough, actual model/provider access, browser acoustic acceptance and remote deployment remain **not run**. Earlier machine/offer prices in the runbook are historical observations and must be rechecked before any authorized rental.

## Monorepo migration verification — 27 November 2026

The agent and speech worker moved from `services/` to `apps/agent/` and `apps/speech/`. Developer/operator implementations moved to `tools/`, with forwarding entry points preserved under `scripts/`. Earlier sections below describe the layout at the time of their checks.

| Check | Observed result after migration |
| --- | --- |
| Root `task check` | Passed: locked uv/npm install, Ruff, **100 backend tests passed / 1 intentional skip**, **13 frontend tests passed**, TypeScript and production build |
| Python/npm pin comparison | All external package versions unchanged; uv adds only the local workspace coordinator and updates the agent's local source path; npm lock moves to the root |
| Worker dependency boundary | Independent Python 3.11 requirements lock retained unchanged outside the uv workspace |
| Task build skipping | Unchanged build skipped; deleting generated `dist/audio-worklet.js` caused rebuild; next unchanged build skipped |
| Task TypeScript command | `task dashboard:typecheck` passed |
| Compatibility scripts | All shell wrappers pass `bash -n`; legacy preview starts the moved application and serves readiness, dashboard and worklet; both old/new runtime-proof CLI entry points load |
| Repo skill metadata | Both skill names match their directories; frontmatter fields and UI metadata validated; automatic discovery not exercised because `.agents/` is read-only |
| Compose / images | Proof override configuration validated; both app and speech images rebuilt successfully from moved Dockerfiles |
| Container smoke | Rebuilt app became healthy; readiness, business-data path, dashboard and worklet checks passed; container stopped afterward |

The first immediate post-start container request ran before Uvicorn was ready and received connection refused. After startup completed, the same checks passed and Docker reported healthy; no runtime fix was necessary. The one-process boundary was preserved. No model pins, runtime business logic, provider requests, real calls or paid infrastructure were changed by this migration.

Use `docs/monorepo.md` for current commands. Git diff/branch and affected-only checks remain unavailable because this checkout exposes no Git metadata. GPU/provider proof, browser acoustic measurements, listening, resilience and telephone acceptance remain **not run**.

## Continuation verification — 27 November 2026

The following checks were freshly reproduced in `/home/geek/workspace/cadence-voice-agent`. The earlier report below is retained as handoff evidence; its worker-test count was not independently rerun in this continuation.

| Check | Fresh observed result |
| --- | --- |
| Locked application install | `uv sync --locked` passed with Python 3.12.14; no lockfile changes |
| Backend suite | **100 passed, 1 intentional skip**, 7.42 seconds |
| Python lint | Requested Ruff command passed |
| Locked dashboard install | `npm ci` passed with Node 24.21.0 / npm 11.19.0 |
| Frontend tests | **13 passed**, three files |
| TypeScript / production build | `tsc -b` and Vite production build passed |
| Real browser sample flow | In-app browser against the running Uvicorn backend: business lookup → callback request → completed exact readback → later explicit “Yes, please” → saved callback → end → deterministic summary |
| Durable sample write | SQLite `tool_runs` contains exactly **one** successful `create_callback_request`; summary reports one saved local request |
| Compose validation | Base + loopback proof override, with live profile, passed `config --quiet` |
| Docker images | `docker compose --profile live build` completed for **both app and speech** using existing pins |
| Container startup | `docker compose up -d --no-build app` passed; container became healthy; internal readiness returned demo/ready and dashboard returned HTTP 200 |
| Worker image import smoke | With networking disabled, imported Torch, Chatterbox Turbo, faster-whisper and `speech_worker.app`; Google SDK **3.6.1**; `torch.cuda.is_available()` returned **false** |
| Runtime proof CLI | `scripts/runtime_proof.py --help` passed; live proof was not invoked |

The default shell Python is 3.14.4; uv selected the required 3.12.14 interpreter. The workspace's `.git` directory exposes no Git metadata, so branch/status/diff history could not be inspected. `.env` did not exist and was copied from `.env.example`; no existing configuration was overwritten. A Gemini key is present in the process environment; its value was not printed, and provider/model access remains unverified. Operator, signing, worker and Twilio credentials are not configured in the inspected environment/template.

Initial sandbox attempts encountered a read-only uv cache, package-registry DNS failures, a hung TestClient startup and denied loopback binding. Approved retries outside those restrictions passed the checks above, using a temporary uv/npm cache. The stalled sandbox test runs were terminated. The Playwright connector's Chromium snap could not launch because snap-confine lacked a required capability; the in-app browser completed the sample flow instead. These failures did not require application-code or dependency changes.

The local application was stopped before starting the container; the sample container was stopped after verification. Only one application process ran at a time. Local sample data remains under ignored `runtime/`; Docker sample storage remains in its named volume. No paid inference or phone calls were initiated.

**Current live blocker:** this host exposes no NVIDIA device or `nvidia-smi`, Docker advertises only runc runtimes, and the built worker reports CUDA unavailable. No authorized remote GPU host or permitted caller WAV was supplied. Worker authentication and operator credentials also need configuration on that host. Supply an existing authorized GPU host/access method and a permitted 0.5–30 second, mono PCM16 16 kHz English WAV to continue. Do not rent infrastructure or initiate telephone acceptance without explicit authorization. Live speech, browser acoustic timing, listening quality, resilience and telephone gates remain **not run**.

## Previous handoff checks

| Check | Observed result |
| --- | --- |
| Full application Python suite | **100 passed, 1 skipped**, 6.70 seconds in the final combined run |
| Worker speech/decision contract suite | **21 passed** in a separate Python 3.11 environment with the worker API dependencies, including google-genai 3.6.1 |
| Frontend tests | **13 passed**, three test files |
| Python lint | Fatal-error-focused Ruff configuration passed |
| TypeScript and production build | `tsc -b` and Vite build passed |
| Application dependency environment | `uv lock` and `uv sync --locked` completed with 84 resolved packages |
| Worker dependency resolution | Complete 144-package lock resolved for Python 3.11 |
| Browser sample flow | Started a session, streamed a business lookup, staged callback details, confirmed the full readback, saved exactly one callback, ended session and generated its summary |
| Browser regression | Completed sample text remains labeled Sample output after session stop; it is no longer falsely labeled Interrupted |
| Phone UI boundary | Unconfigured phone transport and call controls displayed as disabled; no call was initiated |

The skipped test in the application environment is intentional: it tests the native Decisions API in the newer Google SDK. The app's PydanticAI dependency requires the older SDK. That test passed in the separate worker environment using the actual official SDK against a mocked HTTP transport. The 21 worker checks overlap with contract checks in the app run; these counts must not be added as if they were all unique tests.

## What those tests cover

- Binary framing, byte order, malformed packets, sequence/sample-offset checks and cross-language vectors.
- Scoped expiring credentials, exact browser origins, wrong-session and expired WebSocket credentials, API authentication and single-session admission.
- Atomic ordered events, persistent callback outcomes, repeated idempotency keys, changed arguments and restart recovery.
- Interrupted or uncancellable synthesis, stale audio rejection, stale tool-run rejection, pending queue cancellation and bounded shutdown.
- Exact callback readback completion, early yes, changed details, duplicate acknowledgments and completed-tool survival.
- Concurrent summaries, retries, usage accounting, duration/cost guardrails and frozen session allocation after stop.
- Native audio-decision request/response shape, invalid responses, timeout, evidence/score separation and historical turn linkage.
- Real Pipecat pipeline initialization with bundled CPU Silero, silent audio, utterance pre-roll, overlong input and reset/mute behavior.
- Twilio webhook signatures, account/number binding, explicit allowed-number dialing, durable dial idempotency, invalid media authentication and clear-related marks.
- Browser state replay, sample/live transcript distinctions, capture resampling, anti-alias filtering, actual worklet rendered progress, stale output and overflow handling.

The browser check used the application's real local HTTP/WebSocket endpoints and SQLite. Text replies and summary were the explicitly labeled deterministic sample driver. It did not use browser speech synthesis or a substitute model.

## Previous handoff environment gates

The continuation results above supersede the Docker/credential observations in this historical table. The live GPU, acoustic, resilience, telephone and billing gates remain open.

| Gate | Specific missing resource or evidence |
| --- | --- |
| Chatterbox/Whisper GPU warm-up and inference | No NVIDIA CUDA runtime/GPU or model weights loaded |
| Paid conversational model and native audio decisions | No Gemini API credentials or provider quota/access configured |
| Voice quality, phrase joins, laughter and echo behavior | No actual model speech or human/device listening pass |
| First-audible p50/p95 and interruption p95 | No live microphone-to-GPU-to-speaker measurement |
| Five-minute audio / thirty-minute resilience | No live voice session conducted |
| Real inbound/outbound telephone | No Twilio credentials, purchased number or authorized test destination configured |
| Docker image build/start | Docker executable/runtime is not available in this workspace |
| Real billing reconciliation | No paid usage incurred or invoices generated by these checks |

Run `scripts/runtime_proof.py` on the configured GPU host first. Then follow `docs/acceptance.md`. Keep every gate marked not run until actual evidence exists. The source archive excludes local test databases, credentials, virtual environments, node_modules, model caches and raw audio.

## Sesame-informed application timing pass

The public-source research and limitations are in [Sesame application techniques](sesame-application-research.md). The [real-provider browser report](../evidence/sesame-techniques-browser-e2e.json) verifies one synthetic-microphone turn, incremental PCM rendering, two completed phrase acknowledgments, mute and stop. Final playback acknowledgment proxy: 3.87 seconds; worklet starvation: zero events in that trial. This remains above the 3-second target and does not establish physical audibility, natural voice quality or latency percentiles. No GPU was rented or model changed.

## Native decision-model turn-taking and filler

[Browser evidence](../evidence/context-turns-browser-e2e.json) verifies a native backchannel preserving playback generation, a correction followed by a rendered answer, a paused request staying in one ASR/capture turn, and a separately acknowledged same-voice filler. The correction used the sustained-speech fallback, not a successful provisional native interruption classification. Initial pause trials failed on stale partial ASR/marginal native completion; the same fixture passed after regression-tested gates. Two synthetic-microphone scenarios do not establish physical audibility, classifier accuracy, naturalness or latency percentiles.

`task check`: 203 backend tests passed, one skipped; 25 frontend tests passed; Ruff passed; dashboard build passed. No new credentials/GPU/model downloads were needed. Sesame's public demo code was re-inspected; its browser bundle does not disclose the private semantic turn-taking implementation.

## Decision latency optimization

The same synthetic microphone fixtures were repeated against real Singapore speech/decision and Frankfurt conversation providers. [Browser comparison](../evidence/decision-latency-browser-e2e.json) verifies acknowledgment preservation, interruption handling, the paused sentence remaining one caller turn, filler and rendered replies. Services response acknowledgment was 4.46 → 3.94 seconds; paused-request response was 5.40 → 4.67 seconds. Completed decision calls were about 0.52–0.54 seconds versus approximately 0.86–0.97 seconds in the earlier browser run. These are individual observations with variable provider/model timing, not percentiles or a controlled repeated A/B test.

The final services/correction trial had zero worklet underruns; the paused trial had one 32-ms underrun. Turn-taking remained correct. Exact-match decision reuse was not observed in these ASR-varying browser fixtures; offline cases exercise reuse and reject changed words/voiced audio/question/callback context. The correction used the labeled sustained-speech fallback as before.

[Native provider probes](../evidence/decision-latency-probe.json) isolate question count and connection retention: single questions roughly halve input tokens with little warm RTT change; retaining a connection across six seconds measured 538 ms versus 867 ms with the default expiry. Optional HEAD preparation measured 563 ms for the subsequent inference versus a 1,029-ms cold call. Each small probe carries its own sample counts and limits; an HTTP 400 HEAD result is not model readiness.

Final `task check`: 224 backend tests passed, one skipped; 25 frontend tests passed; Ruff passed; dashboard build was current. No dependency, credential, region or conversational-model changes were needed.


## Selectable GPT-Live voice — 2026-12-03

The local default is GPT-Live (`gpt-live-1.1`) over native WebRTC, using client delegation to the existing Frankfurt PydanticAI/Qwen backend. Voice lab selects GPT-Live or the retained Qwen pipeline before session creation; the Live model selector also exposes `gpt-live-1`. The selected provider/model are stored per session. No dependency or lockfile change, GPU rental, or phone call was required.

[Real synthetic-browser evidence](../evidence/gpt-live-browser.json) verifies an actual OpenAI session, caller/assistant captions, one delegated approved business lookup, positive inbound decoded audio energy, graceful closure with final voice usage, and retained voice cost after stop. The final Live trial reported 25 seconds of voice usage. A separate Qwen session completed its rendered reply using the same synthetic question. The earlier Live control trial exercised mute/unmute, deterministic operator pause and provider selection after stop. The initial long control trial exposed voice cost dropping after teardown; the corrected final trial retained the charge.

Native captions do not become heard phrases or callback authorization. Offline tests verify exact callback readback through the tracked PCM player and source-generation/replay boundaries. Live callback confirmation, human microphone prosody, physical listening, real phone behavior and comparative latency percentiles were not accepted by these trials. Native packet/caption timestamps are not comparable to the pipeline's EOS-to-render metric.

`bash tools/check.sh`: 271 backend tests passed, one expected skip; 27 dashboard tests passed; Ruff, clean npm install and production build passed. See the [Live runbook](gpt-live.md) for credentials, per-session selection, direct audio routing, callback voice differences, cost assumptions and interruption behavior.
