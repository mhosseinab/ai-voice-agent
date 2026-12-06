# Audio-aware turn decisions: investigation and proposed audition

Research date: 2026-11-27. The investigation below led to the observation-only implementation described at the end; it does not enable acoustic control.

## Finding

Use acoustic evidence together with dialogue context. Avoid making an additional remote decision request a prerequisite for every reply. A deadline can prevent additional waiting, but cannot guarantee an audio judgment is available or correct before that deadline.

This follows the acoustic/context distinction in [Sesame TurnBench](https://www.sesame.com/journal/turnbench); it is not a claim that Sesame uses the models below. Public demo code does not reveal their server-side turn policy.

## Candidates

| Candidate | Evidence and role | Constraint |
| --- | --- | --- |
| Gemini Decision 1 | Native typed decisions over audio and context. The [audio API documentation](https://aistudio.google.com/docs/decisions-api#audio) explicitly covers pacing, vocal tone and hesitant delivery without transcription. Suitable for an audio decision-model audition. | Remote request/response; [Live API unsupported](https://aistudio.google.com/docs/models/gemini-decision-1). Account access, routing and actual latency unverified. |
| Krisp VIVA Interrupt Prediction | Dedicated acoustic floor-taking decision model. [Official documentation](https://developers-docs.krisp.ai/docs/interrupt-prediction) distinguishes actual interruptions from acknowledgments and returns an interruption probability. | Requires SDK/model access. Threshold trades earlier interruption against false cancellation; short input frames are not a semantic-latency guarantee. |
| Pipecat Smart Turn V3 | Local ONNX CPU model for end-of-turn decisions using intonation and linguistic signals. [Official overview](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/smart-turn-overview). Model file is already present in Cadence's environment. | Endings only; does not solve overlap intent. Not enabled by this proposal. |
| Current Alibaba decision endpoint | Keep dialogue context decisions. Its [documented request schema](https://help.aliyun.com/en/model-studio/decision-model-api) supports text/image, with no documented audio input. | Cannot treat the current transcript decision as hearing hesitation or emphasis. |

Specialist turn detectors and a general typed-question Decisions API are different model interfaces. Neither requires hand-written rules such as “rising pitch means unfinished.” Neither documents reliable standalone pitch/emphasis measurements for our use case.

## Cadence integration

1. Tap existing microphone PCM beside VAD/ASR. Maintain a bounded memory-only audio window. Feed a streaming interruption model continuously, including agent playback state.
2. Ask behavior-specific questions: “Is the caller holding the floor?” and “Is this overlap an acknowledgment, taking the floor, or unclear?” Include recent dialogue and whether the agent asked a question. Do not infer intent from volume alone.
3. Run acoustic work concurrently with capture and existing decisions. Use at most one remote audio request in flight, coalesce newer evidence and reject stale generation/revision results. Do not chain audio decision, transcript decision and response generation serially.
4. Keep the current scheduling deadline. A late/unavailable acoustic judgment falls back to the current controller; it never extends that deadline. Local inference also needs a bounded off-event-loop execution path.
5. Derive agent-speaking state from browser-rendered playback acknowledgments, including fillers. Cadence's custom playback path needs this bridge before using Pipecat's Krisp strategy; queued TTS is not rendered speech.
6. Keep question/callback confirmation guards and generation cancellation rules. An acoustic decision cannot authorize a business action or establish that a readback was heard.

Relevant code: `apps/agent/voice_agent/{pipeline.py,turn_taking.py,decisions.py}`. Existing worker `apps/speech/speech_worker/decision_native.py` already packs bounded memory-only WAV for Gemini audio decisions, but its questions concern response style rather than turn-taking. Starting that worker also initializes GPU speech inference. For an isolated hosted audio audition, direct native REST via the existing HTTP client avoids that startup and the app/worker Google SDK version conflict.

## Recommended sequence and access

First audition a local acoustic end-of-turn signal and, if access is available, Krisp interruption prediction. Keep the current context decision as a guard. This is the strongest route to avoiding added network delay. Requires Krisp SDK credentials/licence and model files for the interruption component; no rented GPU.

If a general audio Decisions API is preferred, audition Gemini in shadow mode first, using a securely provisioned key with model access. Verify routing and measured round trips before allowing it to control turn timing. It is not a drop-in continuous streaming detector.

Shadow mode records decisions/timings only and does not control speech. Evaluate the same words with different delivery: continuing hesitation, completed thought, encouraging “mm-hmm,” questioning “mm-hmm?”, emphatic correction, explicit stop, and echo/noise. Include “yes” after an agent question and interrupted callback readback. Human prosody recordings with permission are necessary; synthetic browser audio alone is insufficient evidence.

For a representative acceptance pass, compare baseline versus candidate p50/p95 reply latency, onset-to-audio-clear latency, premature replies, false interruptions and missed deadlines. Enable control only if timing and error rates improve together. The synthetic audition below is an initial check, not that representative acceptance pass.

## Observation audition

`VOICE_AUDIO_TURN_OBSERVATION=true` enables local Smart Turn v3.2 CPU observations for the hosted browser path. Existing native transcript decisions retain all turn-taking authority. The new `turn.audio.observation` event appears in authenticated session exports; see `docs/protocol.md` for its fields and bounded scheduling. There is deliberately no acoustic control mode to enable accidentally.

The initial offline adapter smoke run used existing synthetic PCM fixtures: incomplete prefix 92 ms, completed continuation 60 ms, short acknowledgment 70 ms, full request 52 ms (rounded inference compute times, not response latency). These examples do not establish accuracy on human hesitation, pitch or emphasis. The acknowledgment's endpoint score must not be interpreted as interruption intent.

### Browser comparison, 2026-11-27

Fresh Chromium baseline/off and observation/on sessions used identical synthetic microphone fixtures through the real ASR, conversational and TTS providers. Both conditions preserved the paused sentence as one caller turn, preserved the short acknowledgment (ASR transcribed it as “uh-huh”), and processed the later correction using the existing sustained-speech fallback. Both observation trials completed rendered replies with zero reported playback underruns and no application error events.

| Reply | Baseline render acknowledgment | Observation render acknowledgment |
| --- | ---: | ---: |
| Initial services question | 3.34 s | 5.09 s |
| Correction | 3.15 s | 2.81 s |
| Paused sentence | 4.62 s | 5.78 s |

The five acoustic inferences took 54–85 ms. The controller did not await them; blocked-inference integration tests verify this independently. The observed slower services/pause replies coincided with higher first-model-text times (0.93→2.53 s and 1.31→2.37 s). Endpoint wait was approximately unchanged or shorter. One trial per condition cannot attribute performance causally, demonstrate zero overhead, or establish percentiles.

Crucially, the local detector scored the unfinished prefix complete at 0.75 once captured with the real browser VAD/pre-roll/trailing silence. The existing native decision held the turn and preserved the continuation. This differs from the isolated prefix smoke run: clip framing matters. Keep observation only; do not enable acoustic control or tune a threshold from this single example. Use labeled human prosody and repeated matched trials before considering control.

The local `.env` now enables observation. The default example setting remains off; no acoustic control mode exists. See `evidence/audio-turn-observation-browser.json` for functional checks, timings, source fields and limitations, and `output/playwright/audio-{baseline,shadow}-{pause,overlap}.png` for screenshots. Browser synthetic audio and render acknowledgments do not verify physical microphone capture, audible output or naturalness.
