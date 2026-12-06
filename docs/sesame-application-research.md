# Sesame application techniques: evidence and Cadence adoption

Research date: 2026-11-27. This examines public first-party publications and a publicly shipped browser bundle. It does not establish Sesame's private server implementation. No account, live call, microphone transmission or private endpoint was used. Recommendations below are Cadence designs informed by evidence, not a claim to reproduce Sesame's implementation.

## Published evidence

| Source | What Sesame publishes | What this supports for Cadence |
| --- | --- | --- |
| [TurnBench, August 28, 2026](https://www.sesame.com/journal/turnbench) | Timing requires distinguishing actual turn endings from pauses, and actual interruptions from backchannels, noise and echo. Acoustic and linguistic context both matter. Evaluation counts false positives as well as recall and signed latency, with separate end-of-turn and interruption tracks. | Measure premature replies and false cancellations alongside speed. Test pauses, acknowledgments and real floor-taking separately. A fixed silence timeout or a list of backchannel words cannot establish conversational intent. |
| [Voice your curiosity, May 27, 2026](https://www.sesame.com/journal/voice-your-curiosity) | Sesame describes running parallel searches while speaking, incorporating arriving results, and changing direction during an utterance. It describes latency optimization, trained conversational flow, stable character personality, memory shared across voice/text, and screen content that complements speech. | Overlap useful read-only work with speech when correctness permits. Keep spoken responses compact and move dense details to the dashboard. Maintain a coherent character and conversational context. |
| [Crossing the uncanny valley of conversational voice, February 27, 2025](https://www.sesame.com/journal/crossing-the-uncanny-valley-of-voice) | The quality dimensions include contextual delivery, timing, pauses, interruptions, emphasis and personality. The article separates its speech model from the broader problem of conversation and describes full-duplex modeling as future work at publication. | Voice naturalness spans generated sound, dialogue policy and playback timing. The public CSM model alone does not reproduce the demo's complete conversational behavior. |

TurnBench supplies a useful evaluation method; its released data is non-commercial and prohibits voice cloning. Do not automatically add that corpus to this pilot or use its recordings as reference voices. Use repository-owned synthetic examples or appropriately licensed recordings for application tests. The [benchmark viewer](https://turnbench.sesame.com/) and [developer evaluation page](https://turnbench.sesame.com/dev) are primary resources.

These articles do not disclose production prompts, turn-detector thresholds, deployment topology, caching policy, dialogue model, tool scheduler or the exact relationship between the public CSM release and today's product.

## Observed public browser code

The public landing page at [app.sesame.com](https://app.sesame.com/) explicitly referenced [index-CrUUqg8p.js](https://app.sesame.com/assets/index-CrUUqg8p.js). The fetched bundle was 1,738,041 bytes; SHA-256:

```text
54c773517b787cd94e9594085bf193d104850589b761d722d631225aafc515a9
```

Bounded manual inspection found the following shipped code paths. Offsets below are decoded JavaScript character offsets, not byte offsets or source line numbers. A bundled path can be a dependency or inactive code; static presence does not prove its use in a particular production call.

| Observation | Artifact location | Confidence and limit |
| --- | --- | --- |
| Construction of `RTCPeerConnection` with ICE and connection-state handling. | Approximately 1,112,173 | Direct static observation of a WebRTC transport implementation. Does not identify the server architecture. |
| Microphone capture through `getUserMedia`, audio-source/analyser wiring, and configurable input warmup muting. | Approximately 1,045,383 | Direct static observation. A default `inputWarmupMs` value is zero; this is not evidence of a production warmup delay. |
| Remote audio attached through `audioElement.srcObject`, followed by `play()`; pause/play used for output muting. | `connectAgentAudio`, approximately 1,047,287 | A native browser media playback path is present. It does not establish perceptible sound at the user's selected physical device. |
| An audio-activity latency monitor samples analysers every 20 ms and estimates response delay between the last detected user activity and agent activity. | `class Fxe`, approximately 1,096,655 | Client-clock activity proxy. This is not proof of a server turn-taking algorithm, understood words or physical audibility. |
| Buffer underrun count/duration monitoring and WebRTC statistics including jitter, loss, concealment, jitter-buffer delay and RTT. | `class Bxe` / `class Wxe`, approximately 1,099,679 / 1,101,562 | Evidence of transport/playback quality instrumentation, beyond a single request-duration metric. |
| Aggregated latency, underrun and WebRTC quality reporting. | `class Jxe`, approximately 1,106,072 | Evidence of a combined monitoring path; no assertion about collected production telemetry or retention. |

The bundle does not reveal the private conversation policy. Absence of a particular literal or browser API in a bounded search is not proof that a feature is absent.

### Analysis provenance and limitation

REA MCP was unavailable. The `rea-agents@6.7.0` CLI was used without changing global Codex/MCP configuration. Its JavaScript analysis ran out of worker heap while processing the minified bundle: zero JavaScript files parsed and one skipped. Its structural analysis is incomplete and does not independently validate the manually inspected paths above.

- Analysis evidence ID: `ev_cb98e02cff0d28100bd342f8db214786b14f78985c8203c00fbd54e12b1a8ccb`.
- Summary evidence ID: `ev_6c76d7d841f079d735c874311a6d44df22a57441402fbc7f748e6300c0a54155`; summary completion does not repair incomplete parsing.
- Local research artifacts are temporary: `/tmp/cadence-sesame-public-app/`, `/tmp/cadence-sesame-static-evidence.json`, `/tmp/cadence-sesame-static-summary.json`. They are not committed application dependencies.

## Adoption priorities for Cadence

These are proposed application techniques, not reverse-engineered Sesame source.

1. **Remove avoidable audio batching.** Forward usable provider audio incrementally, with bounded queues and immediate stale-generation rejection. Measure first playable audio separately from full phrase completion. Preserve exact completed-phrase playback acknowledgments; receiving or queuing audio does not mean it was heard.
2. **Separate interruption safety from conversational intent.** Cancellation must invalidate the generation before awaiting anything. Beyond that invariant, distinguish genuine floor-taking from short acknowledgments, echo and noise. An acknowledgment word list is insufficient: the same word can interrupt in one context and encourage continuation in another. Any more selective detector needs measured false-positive and missed-interruption tradeoffs.
3. **Evaluate endpointing with pauses.** Test unfinished questions with long pauses and completed short requests. Speed gains that truncate the caller's thought are failures. Adaptive endpointing requires evidence from transcript/acoustic context; a shorter universal silence threshold is not a substitute.
4. **Overlap safe work where useful.** Start read-only information retrieval early and stream grounded speech as information becomes available. Avoid repetitive filler. Cadence must never claim a callback succeeded before durable tool completion, or weaken exact readback and explicit confirmation requirements.
5. **Instrument the audible path.** Record user activity end, endpoint commitment, first model text, first provider audio, first scheduled/rendered audio, completion and underruns. Use a single clock for each interval or explicit correlation between clocks. Browser rendering/activity remains a proxy for physical speaker output. Track latency distributions and false cancellations rather than only a successful-turn average.
6. **Write for conversation.** Use the current question and actual heard history to produce a short useful first response. Preserve interruptions in history accurately. Show longer instructions/details on screen where appropriate. Avoid ungrounded emotion claims or injecting laughter; the transcript decision model does not establish vocal emotion.

## Acceptance scenarios

Use labeled synthetic/offline tests for protocol behavior and separately labeled live-provider/browser trials for quality and latency. Include: a mid-question pause, an encouraging acknowledgment during agent speech, genuine interruption, echo/noise, a long question, a clear stop request, interruption while audio is queued, and callback confirmation/readback interruption. Reconnect must not replay audio or execute tools again.

For each live trial report first-audio latency, underruns, premature replies, false cancellations and the listener's continuity/naturalness assessment. A faster API response alone does not prove smooth speech. No live Sesame call or Cadence listening comparison was performed for this research.

## Implementation status: bounded endpoint grace

Cadence now has a conservative English transcript-ending cue for incomplete phrases such as a trailing conjunction or an unfinished name/email introduction. When that cue is present at a streaming-ASR VAD stop, a bounded grace period allows speech to resume in the same ASR stream and generation. Completed questions proceed without that extra wait. Stop/reset cancels the pending grace and recognition. This is a small heuristic, not a learned conversational turn-taking model or a reproduction of Sesame's policy.

`tests/integration/test_turn_timing.py` uses the real Pipecat lifecycle with an explicitly fake session and ASR. Fourteen offline cases passed, covering cue boundaries, no extra wait for a completed question, resumed PCM continuity with one recognition stream, cancellation on close/reset, and actual timer expiry. Resume/cancel tests control elapsed grace time to avoid machine scheduling changing the test scenario; expiry is tested separately with a real timer. Ruff passed for this file. These checks establish bridge behavior only, not speech quality or live latency.

Context-sensitive backchannel discrimination, learned endpointing, physical audibility and a listener comparison against Sesame remain unproven. The endpoint heuristic does not implement those capabilities.

## Focused second inspection: turn control, output and fillers

The public landing HTML and its declared JavaScript were fetched again on 2026-11-27. The script URL, byte count and SHA-256 above were unchanged. This pass used bounded manual static inspection, without executing the application or repeating the failed minified REA parse. Offsets remain decoded character offsets in that exact bundle.

| Target | Observed shipped code | Interpretation boundary |
| --- | --- | --- |
| User/agent speech states | `Fxe.handleUserFrequencies` around 1,097,454 updates `user_talking`, `user_paused` and a last-user-activity timestamp. `handleAgentFrequencies` around 1,098,119 updates `agent_talking`/`agent_paused` and records response latency. | These states belong to the latency monitor. They do not demonstrate that the browser decides when to interrupt or answer. Reusing the idea for activity instrumentation is justified; copying its frequency thresholds as a conversational policy is not. |
| Voice/activity payloads | `rce` at 515,189 validates `{activity: string}`; `sce` at 515,356 validates `{voice: string}`. The enum contains `client_activity_state` / `client_voice_state`; the receive switch around 525,000 does not act on those variants. | The schema gives no vocabulary or semantics for these strings. It cannot establish a backchannel classifier, speech-start/stop protocol or turn controller. |
| Generic agent/directive messages | `dce` at 515,971 validates `{content: string, is_quiet: boolean}`. `_Re.sendDirectiveEvent` at 1,037,070 constructs `directive_session_event`. Generic `agent` messages contain `type`, `content` and `created_at`. | This is an extension point visible in a shared client. No concrete caller of `sendDirectiveEvent` was found in the inspected bundle. `is_quiet` does not establish a filler or interruption mechanism. Cadence already has typed session events; no generic directive subsystem is needed. |
| Output stop/mute | `ERe` at 1,046,738 owns an HTML audio element. `disconnect` pauses it, clears `srcObject`, stops a remote track if present, and disconnects the source. `setMute` around 1,047,780 uses pause/play. UI call sites at 1,713,488 and 1,716,952 mute during call-exit paths. | This shows output lifecycle handling. It is not evidence of automatic barge-in ducking or a recoverable playback queue. Cadence should preserve its generation-based stale-audio gate and make stop/reset clear queued audio explicitly. |
| Cached sound playback | `yRe` at 1,031,471 has `precacheAudio` and `playAudio`, decoding a cached asset and playing a buffer through a gain node. Call setup at 1,139,143 onward invokes it for input-ready/connected chimes and a ringtone; teardown invokes the disconnected chime. | This is notification audio, not observed spoken filler generation. Do not present a new Cadence filler scheduler as reverse-engineered Sesame behavior. A local cached acknowledgement would be our own candidate technique and must remain cancellable, occasional and semantically appropriate. |
| Thinking/typing | `Lce` at 517,087 declares a `typing_start` message and transport callbacks forward it. No concrete UI registration or speech-filler mapping was found in this bundle. | A text-chat typing event does not prove an audible thinking state. |
| Responsive visualization | The callback at 1,709,652 reads input/output frequency arrays, calls the visualizer's `audioFeed`, and repeats with `requestAnimationFrame` while the call is active. | Audio-driven visual feedback is a concrete client technique. Cadence can use rendering/activity measurements to make listening/speaking states honest without treating the animation as audibility proof. |

Bounded literal searches found no `backchannel`, `duck`, `filler`, `thinking`, `user_speech`, `agent_speech`, `speech_start` or `speech_end` matches. The five case-insensitive `interrupt` matches belonged to unrelated iterator/router/animation code. This is a search result, not proof that Sesame lacks these features: private server logic, generic messages and minified names remain opaque.

The actionable inspiration from the second pass is restrained: clear output lifecycle, audio-driven feedback, and measurement of activity/continuity. Context-aware interruption handling and useful delay acknowledgements remain Cadence designs supported by the published conversational goals; the public JavaScript does not disclose their production algorithms.

## Implemented application changes

- Singapore TTS PCM now leaves the app before the whole phrase finishes. The sample total remains unknown until native completion. Callback confirmation still requires completed rendering of the exact readback; partial playback cannot authorize a write.
- Output pacing follows the PCM sample timeline, with at most 120 ms of catch-up after a stall, rather than adding scheduler overhead to every packet. A regression simulating 1 ms overhead per 20-ms packet demonstrates the old half-second drift over ten seconds.
- Explicit short stop/wait requests yield without producing another model/tool reply. Sustained speech still invalidates the old generation immediately.
- Spoken-response instructions favor a compact answer to the current question, corrections, natural contractions and no invented emotional reactions or repetitive introductions. Prompt instructions do not guarantee model compliance.
- The dashboard reports first native speech chunk timing and browser starvation count/duration. This separates slow synthesis from delivery gaps. These metrics do not certify physical audibility.

The implementation retains the current WebSocket transport. Static evidence of WebRTC in Sesame's public bundle does not establish that migrating transports would resolve Cadence's measured local scheduling or provider-cleanup problems. No new media server, model, GPU rental, voice cloning, persistent audio capture or parallel tool-execution subsystem was introduced.

### Transport-cleanup finding and live trial

A direct Qwen probe received its last PCM at 1769.99 ms and native `task-finished` at 1770.05 ms. Cadence's generator previously waited for the transport close handshake, returning EOF only at 2947.48 ms. That withheld the reserved final packet for an additional 1.18 seconds. Successful ASR/TTS completion now returns at the native task boundary, with transport cleanup tracked separately and drained at shutdown. Failure/cancellation cleanup remains owned and awaited. This is a Cadence implementation finding, not a claim about Sesame's private code.

The final Chromium trial used synthetic microphone input and real Singapore speech/decision plus Frankfurt conversation providers. It verified capture, correct business-tool reply, streamed rendering before native EOF, two fully rendered phrase acknowledgments, return to listening, mute and stop. It measured **3.87 seconds** from server endpoint to first received playback acknowledgment and **zero worklet starvation events**. ASR finalization took 498 ms and the first TTS chunk took 1.21 seconds. The 3-second response target is still unmet. One trial does not establish a latency distribution, physical speaker output or naturalness.

Diagnostic single-turn observations during the fix were 323 starvation events/2.41 seconds before pacing correction, 2 events/1.65 seconds after pacing correction, and zero after native-completion cleanup. Wording/provider timings varied; these observations are diagnostic evidence, not a controlled A/B benchmark. A pre-existing CSP-blocked data-URL font appeared in the console; the audio flow completed.

Evidence: [browser report](../evidence/sesame-techniques-browser-e2e.json), [browser screenshot](../output/playwright/sesame-techniques-browser.png). Offline verification at this stage: 159 backend tests passed, one skipped; 23 frontend tests passed; Ruff and dashboard build passed. No human listening score was assigned.

## Current adoption: native decision-model turn control and brief filler

The next implementation uses the existing Singapore `decision-model` System One API for semantic turn-taking, per operator direction. No local vocabulary classifier or additional learned endpoint model is used on this path. Pipecat/Silero still supplies VAD/audio frames. Native custom questions return overlap intent and P(turn complete) from bounded transcript/context, including the current assistant statement/question and pending confirmation flags. This is text/context evidence; it does not reproduce Sesame's undisclosed acoustic turn policy.

Native completion requires P(yes) >= 0.9 to commit immediately; marginal/unavailable evidence holds a bounded grace. Backchannels require a native selected probability >= 0.8 after final ASR, and a pending question/callback response can never be dropped. Provisional interruptions require native selected probability >= 0.7; sustained voiced speech retains a 1.2-second conservative yield fallback. These are pilot operating thresholds, not calibrated accuracy claims. Generation/revision/text gates reject stale decisions; an endpoint whose ASR text changed can be rechecked once. Provisional overlap requests are bounded to three plus a final decision. Interim ASR terminal punctuation is removed from endpoint model input because it is guessed, not proof of semantic completion.

A real browser pause trial initially failed: the native request saw “I'm interested” before ASR supplied “in,” and a marginal completion result was accepted. The implementation now rejects stale transcript evidence and holds marginal completion probabilities. The repeated identical fixture produced one transcript, “I'm interested in. Your website maintenance service.”, with a native hold probability of 0.669 and one continuation in the same capture generation. Punctuation is preserved in the final transcript rather than silently rewriting provider output.

The real-provider overlap trial classified the short synthetic acknowledgment as a native backchannel (approximately 0.998 selected probability) without clearing the active generation. The later correction yielded through the explicitly labeled sustained-speech fallback while its partial native decision was unclear/stale; its completed transcript then received a rendered answer. This does not certify native interruption accuracy or sub-300-ms acoustic stopping.

A same-voice “One moment.” is warmed at session start and cached in process memory only. Its real clip was 1.04 seconds and received an exact rendered completion acknowledgment. It has a delay/cooldown, is suppressed for stop requests/callback readbacks, and never enters answer history or callback authorization. Pending filler yields to ready answer audio; already started filler finishes its short FIFO tail without mixing. The public Sesame bundle did not establish that Sesame uses this filler technique; it is a Cadence addition requested by the operator.

Final evidence: [native turn-taking browser report](../evidence/context-turns-browser-e2e.json), [overlap screenshot](../output/playwright/context-turns-browser.png), [pause screenshot](../output/playwright/context-pause-browser.png). Both used synthetic microphone input and real providers, not a physical microphone/listening assessment. Final offline checks: 203 backend tests passed, one skipped; 25 frontend tests passed; Ruff and dashboard build passed. No dependencies, downloaded weights, rented GPU or new credentials were added.

Native contract sources verified: [System One API](https://help.aliyun.com/en/model-studio/decision-model/), plus the local official-doc mirror `bailian-docs-llm-wiki/raw/model-api-reference/decision-model/decision-model-api.md`. `noul` remains native P(yes), not confidence or an acoustic emotion score.
