# WebSocket and audio protocol v1

## Selectable GPT-Live voice

Operator-authenticated configuration routes: `GET /configuration` returns the live version, the working draft (or `null`), version history and choices; `POST /configuration/draft` saves the one draft (revision-checked against the live version; a draft equal to live is cleared); `POST /configuration/draft/discard`; `POST /configuration/publish` and `POST /configuration/restore` take `{"revision": <live revision>}` and are blocked by any active session. Legacy `POST /configuration` still publishes directly. `POST /sessions` accepts `"configuration": "draft"` for a browser test of the draft and `"language": "fa"|"en"` for a one-test language choice (recorded as `language_override`; Farsi with the Qwen pipeline is refused with 409); the draft is applied to that session only and the live version is restored when it ends. Phone sessions always use the live version. Panel knowledge (documents or opening hours) replaces the starter source; removing it restores the configured file. The same instructions, manner and language feed both voice and backend instructions; callback confirmation gates are unchanged.

`GET /conversations` derives per-call outcome, first question, unanswered lookups (`known:false` business lookups or non-sample summary unresolved items), callbacks and cost from saved evidence without model calls; `POST /conversations/{id}/review` with `{"resolved": bool}` marks a flagged call handled. `GET /usage` returns tracked month/project cost and budgets. `POST /knowledge/extract` accepts a raw file body (≤5 MB, filename in the URL-encoded `X-Filename` header) and returns plain text from `.docx`, `.pdf`, `.txt`, `.md`, `.json` or `.csv`; files are parsed, never executed or rendered, and scanned PDFs without a text layer are rejected.

`VOICE_LANGUAGE` fixes the voice and business backend language for a session (`fa` or `en`). Live receives the configured business identity at creation; every delegated business turn reads the approved `overview` through the existing read-only business tool before model execution. The business source and sample-data flag are recorded in session configuration. Native captions are grouped by caption ID for bounded context, with connection-specific IDs preventing collisions after resume; they remain unverified playback evidence.

Browser session creation accepts `voice_provider=pipeline|gpt_live` and an allowlisted `voice_model` for Live (`gpt-live-1.1` or `gpt-live-1`). The selected provider/model are immutable session metadata, independent of the shared business backend. Sample and phone sessions keep the pipeline. `/health/ready` includes configured `voice_profiles`; readiness is not proof of provider access.

For GPT-Live, the operator-authenticated `POST /sessions/{id}/live` accepts a bounded SDP offer and returns only the SDP answer/model. A private server-side connection owns delegation; OpenAI credentials never go to the browser. Native microphone/output use WebRTC. The existing audio WebSocket becomes output-only for tracked callback readbacks and rejects microphone packets. Legacy microphone/VAD/ASR behavior is unchanged on the pipeline profile.

`live.caption` carries role, text delta, caption ID, approximate native session-timeline start/end, and `playback_verified=false`. Caption grouping is display-only, not turn completion or playback proof. `live.delegation` and `live.backend.request` identify application-owned backend requests. Replayed delegation IDs do not execute work again. Stale generations cannot return results or run new business tools.

For an exact readback, `live.output.blocked` supplies an opaque token. The browser mutes native output and returns `live.output.blocked.ack` with that token. Only then can tracked PCM readback play. `live.output.unblocked` restores native output on subsequent caller speech. Existing rendered acknowledgments remain the only callback playback proof. Native captions never populate heard phrases or authorization.

Live operator interruption pauses and closes the native connection before explicit resume; event loss also stops local native media. Reconnection does not replay audio or execute tools. Provider duration and finalization are recorded separately from token usage. See [Live comparison runbook](gpt-live.md) for costs, voice differences and acceptance limits.

The API serves the dashboard on the same origin. `POST /auth/login` exchanges the operator token for an HttpOnly SameSite=Strict cookie. Local loopback-only sample mode also supports `POST /auth/demo`. Cookies authorize REST; session credentials authorize the two WebSockets. Browser origins must exactly match `VOICE_ALLOWED_ORIGINS`.

`POST /sessions` returns a `session_id` and short-lived `credential`. Open sockets with subprotocols `cadence.v1` and `credential.<returned-token>`. The server selects `cadence.v1`. Do not put tokens in URLs or persistent browser storage.

## Channels

| Path | Direction | Content |
| --- | --- | --- |
| `/ws/sessions/{id}/events?after=N` | Both | JSON events and explicit controls; replay begins strictly after N |
| `/ws/sessions/{id}/audio` | Both | Versioned PCM packets; never replayed |

Every server event contains `protocol_version`, `session_id`, `event_seq`, `event_type`, UTC `timestamp`, `data`, and relevant `turn_id`/`generation_id`. Sequence numbers are atomic and unique within each session. The event channel is subscribed before replay is read; duplicate sequence delivery is filtered. A slow subscriber is disconnected and recovers from the SQLite log instead of losing control events silently.

Events include session lifecycle, speech start/end, final transcript, assistant text deltas, ready phrases, playback progress/clear, decision updates, tools, timing/costs, summary and safe errors. A late decision retains its source turn; it does not restart or rewrite speech.

Client controls use `{event_type,data}`. Supported types are `control.resume`, `control.mute`, `control.interrupt`, `control.stop`, `playback.progress`, `playback.cleared`, and sample-only `demo.message`. Microphone start/resume is explicit. There is no arbitrary tool-execution control.

## Binary framing

28-byte header; integers are big-endian. The payload is signed little-endian PCM16 mono. Python uses `!4sBBHIIIII`.

| Offset | Length | Field |
| --- | ---: | --- |
| 0 | 4 | ASCII magic `CVAI` |
| 4 | 1 | Version 1 |
| 5 | 1 | Kind: 1 caller, 2 assistant |
| 6 | 2 | Flags: bit 0 marks final packet of a phrase |
| 8 | 4 | Generation ID |
| 12 | 4 | Phrase ID; 0 for caller capture |
| 16 | 4 | Sequence number |
| 20 | 4 | Sample offset |
| 24 | 4 | Sample rate |
| 28 | Remaining | PCM16 payload |

Caller audio is 16 kHz, 320 samples per packet: 20 ms and 640 payload bytes. Capture uses a stateful low-pass resampler and preserves continuity across worklet render blocks. Output packets carry the worker's real sample rate; playback resamples to the browser's AudioContext rate. The maximum packet size is 16 KiB.

Input sequence and offsets are validated within an explicit capture epoch. Generation metadata from the event socket can briefly lag on input while the caller is speaking; it must never be from the future. Output generation is strict: old packets are rejected after clear; duplicates and discontinuous sample offsets are rejected. Server output uses a 10-packet queue; browser playback starts with roughly 120 ms buffered and has a hard overflow guard.

## Playback and audible history

`assistant.phrase.ready` carries phrase ID, exact generated text and sample rate. Streaming speech has `streaming: true` and `total_samples: null` until native provider EOF; `assistant.phrase.completed` then supplies the final total. Buffered providers supply the total immediately. Actual progress originates in the output AudioWorklet and includes generation, phrase, samples rendered and completion. The server checks progress against samples actually sent and requires native synthesis completion before accepting a completed acknowledgment. A complete phrase can enter heard history; a partial phrase never implies a particular last-heard word.

`playback.stats` is an additive client control with `generation_id`, absolute `underrun_events` and `underrun_frames`, and the AudioContext `sample_rate`. The worklet counts zero-filled frames only after an unfinished phrase has begun rendering, excluding idle/startup/completed-phrase gaps. Counters reset on generation changes; stale or regressing reports are ignored. Reports occur at most once per context second plus phrase EOF. These are browser starvation measurements, not physical speaker measurements or playback completion evidence.

Every interruption advances the generation before cancelling work, emits `playback.clear`, flushes output queues and discards older results. The browser immediately clears its worklet and sends `playback.cleared`. Chatterbox's running synchronous inference may finish anyway; the application and worker both reject stale results.

`first_audio_ms` is server end-of-speech to receipt of the first client playback acknowledgment. `playback_stop_ms` is interrupt emission to receipt of the clear acknowledgment. Both include the return network path and are labeled as upper-bound proxies. No client clock value is subtracted from a server clock. An acoustic/loopback measurement is still required to certify first-audible and playback-stop targets.

When either socket disconnects, playback and capture stop and the turn is cancelled. Events may reconnect and replay. Microphone capture resumes only by explicit action. A fresh session credential can be requested through the authenticated REST endpoint. No old audio or tool execution is replayed.

## Telephone boundary

Twilio starts with its signed WebSocket handshake and a session-bound credential in `start.customParameters`. Pipecat's Twilio serializer converts 8 kHz μ-law to internal 16 kHz PCM, and synthesized PCM to 8 kHz μ-law. Outgoing media is paced. `mark` tracks sent audio; `clear` invalidates every pending mark before sending. Clear-related mark returns never certify audible completion.

Raw audio and credentials are not persisted in the event log. Safe exports contain text, tool outcomes, metrics, model/configuration versions and playback markers.

## Hosted Qwen provider boundary

With `VOICE_SPEECH_PROVIDER=qwen`, Pipecat VAD starts a bounded streaming ASR task in Singapore and forwards microphone PCM while the caller speaks. Its final transcript is accepted only if the capture generation is still current and capture is not paused/muted. Interrupt/reset closes the old provider stream. Conversation remains in the configured Frankfurt workspace; its explicit Global scope does not imply EU-only computation. Each text phrase uses Singapore duplex TTS and forwards PCM before synthesis finishes, reserving only the last 20-ms packet to mark native EOF. Neither reconnect nor cancellation replays provider audio.

With context-aware turn-taking enabled on hosted browser sessions, VAD start during rendered assistant audio emits `turn.candidate` while recognition continues without clearing playback. Native decision responses emit `turn.decision` with phase, source generation/revision, availability, native probabilities/confidence, bounded evidence text, round-trip timing and whether the result is current. Only current results can affect the floor. `speech.backchannel` records a native acknowledgment without advancing generation or launching another business reply. Pending questions/callbacks cannot be suppressed as backchannels. `turn.interruption` records native-confirmed or explicitly labeled sustained-speech fallback yielding; its generation gate changes before cancellation, and the caller's existing ASR stream remains active.

At VAD stop, native `turn_complete` can hold a pause (`speech.endpoint_wait`) or commit it (`turn.endpoint`). Resumed speech emits `speech.continued` in the same ASR stream/capture generation. Native decisions receive text/context only. Deadline/uncertainty falls back to a bounded grace and then ASR finalization. `endpoint_wait_ms` records VAD-stop to commit; the response playback acknowledgment proxy includes that wait. The old incomplete-English cue remains only on the feature-disabled/legacy path.

`filler.started` carries text, sample rate, total samples and reserved phrase ID `0xffffffff`; its PCM uses the unchanged v1 framing. `filler.completed` occurs only after native sample completion and validated rendered acknowledgment. Filler does not emit answer `playback.progress`, enter heard answer history, complete a generation or authorize a callback. A clear event stops it; `filler_first_audio_ms` is separate from substantive `first_audio_ms`.

Contextual acknowledgments reuse that same bounded playback path. `filler.started.purpose=contextual_acknowledgment` and `choice` distinguish them from the legacy opt-in stock hold message (`purpose=stock_hold`). `acknowledgment.selected` identifies the native transcript choice, its source turn, selected probability and approved text before scheduling; it is not proof of playback. Missing/uncertain/stale decisions, cooldown, an unready clip, or an already-ready answer mean silence. Pending clips cancel; already-started clips keep FIFO ordering until completion or generation clear. They never grant callback confirmation or count as a substantive answer. The v2 business decision question set includes optional acknowledgment advice and retains null acoustic evidence.

Singapore `decision-model` receives the final transcript rather than PCM. `decision.updated.business_decision` carries typed business intent and native probabilities with source turn, model, region and `input_kind=transcript`. Root acoustic evidence and frustration stay null/unavailable; business classifications do not authorize tools or alter callback confirmation gates.

## Decision scheduling telemetry

Native turn question set v2 requests only the answer needed by its phase; the other answer remains null. `turn.decision.requested` and `turn.decision.cancelled` report capture generation/revision, phase, speculative status and elapsed timing. Completed `turn.decision` events retain the native result and round-trip timing. `turn.decision.reused` identifies a matching capture/text/voiced-audio/context decision, its source revision and whether final ASR has arrived. Reuse does not imply another provider call or repeated token usage.

`turn.transport.warmed` reports the optional session-start HEAD attempt's status/timing. An HTTP error response can establish a transport exchange; it is not model readiness or inference success. Session stop owns cancellation of this nonblocking task.

Early endpoint predictions never release a turn before VAD stop. Default incomplete/uncertain hold expires 1.6 seconds after VAD stop, independently of early prediction completion. A backchannel leaves the current answer clock untouched. A new pending question/callback invalidates older acknowledgment context.

## Local acoustic observation

With `VOICE_AUDIO_TURN_OBSERVATION=true`, hosted browser sessions run the bundled Smart Turn v3.2 CPU endpoint detector on a memory-only snapshot of at most the last eight seconds at VAD stop. `turn.audio.observation` carries `observation_only=true`, model, source generation/revision/voice revision, overlap flag, input duration, completion probability, inference and scheduling timing, and `current`. Missing/failed inference leaves completion/probability null. Resumed speech or a generation/capture change makes the old snapshot stale.

This event never releases an endpoint, cancels playback, discards caller speech, or authorizes a callback. It measures turn completion, not overlap intent: a completion probability is not a backchannel probability. One inference can run at a time; busy snapshots are dropped without queuing. No observation result is awaited by the controller. CPU contention remains measurable overhead. The model is initialized before microphone processing and its optional WAV logging is explicitly disabled. The setting defaults off; there is no active acoustic-control mode.
