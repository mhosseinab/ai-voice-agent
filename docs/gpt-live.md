# GPT-Live and voice-provider comparison

Cadence supports two browser voice profiles. Choose **GPT-Live** or **Qwen pipeline** in Voice lab before starting a conversation. GPT-Live also offers the allowlisted `gpt-live-1.1` and `gpt-live-1` models. End the current session before changing provider/model. This is a narrow provider boundary, not a generic plugin system.

The provider/model choice is captured in each session's saved configuration; it does not mutate the server's settings or an existing session. The Frankfurt PydanticAI business agent and approved tools remain shared. Phone sessions retain the existing pipeline.

## Configure

Keep secrets in the ignored local `.env`:

```dotenv
VOICE_MODE=live
VOICE_VOICE_PROVIDER=gpt_live
VOICE_LANGUAGE=fa
VOICE_OPENAI_API_KEY=<project key with GPT-Live access>
VOICE_LIVE_MODEL=gpt-live-1.1
VOICE_LIVE_VOICE=marin
VOICE_LIVE_MINUTE_USD=0.05
```

Retain the existing conversation provider configuration and Qwen speech credentials. Qwen speech is still used for exact callback readbacks; the Qwen comparison profile also uses its ASR/TTS. For Farsi readbacks, the local configuration selects `qwen-audio-3.1-tts-flash-ava_fa` and sends the documented `other` language hint. Ordinary Live speech keeps its configured native voice. No GPU or new Python/JavaScript dependency is required. The root lockfiles and separate worker environment are unchanged.

`VOICE_LANGUAGE=fa` fixes both voice and backend output to Iranian Persian, including when approved documents or caller quotations are English. `VOICE_LANGUAGE=en` retains the English comparison workflow. The current Qwen streaming comparison ASR does not document Persian support, so that comparison is unavailable in Farsi mode rather than silently forcing English. Native Live supports the Farsi workflow.

Use the [operator console](agent-configuration.md) (Knowledge and Agent) to edit business documents, instructions, manner, voice and the conversation language. Edits stay in a draft that only Voice lab draft tests use; **Go live** publishes them for new sessions (blocked while a conversation is active). Published values persist across restarts and override startup defaults.

Without panel documents, the business source is `VOICE_BUSINESS_PATH` (default `data/business.json`), read on application startup. The supplied Northstar source is explicitly fictional sample data. Panel documents replace these file facts rather than merging with them. Project engineering Markdown and linked documents are not automatically ingested as business knowledge. Each delegated Live request obtains a read-only `overview` through the existing business tool before invoking the backend, so broad service questions cannot skip the source. Session metadata identifies the loaded business, source filename, revision, document titles and sample-data flag.

Restart the one local application with `bash tools/dev.sh`. Open localhost, sign in, select a provider/model and start a conversation. Microphone and speaker selection remain explicit. Readiness reports configuration, not successful provider inference. Project access, billing and network failures are surfaced without exposing keys or provider bodies. Session creation is never automatically retried.

Live audio is sent to OpenAI. The business backend retains its configured provider/region; this is not a claim of EU-only processing. Verify project-specific routing and data policy for an actual pilot. Session creation requests set `store=false`; Cadence still stores its normal transcripts/events and business state locally. Raw reflected caller/provider audio is discarded, and SDP is not persisted in session exports.

## Ownership and playback

- Browser WebRTC carries microphone and native Live output. The authenticated application server exchanges SDP using its private project key.
- One trusted sideband connection owns transcript processing and client delegation. The untrusted frontend data channel cannot submit provider commands or backend results.
- Native delegation metadata contains no task text. Cadence collects bounded caller transcript fragments, preserves their caption timestamps, deduplicates replayed events/delegation IDs, and sends the request to its existing PydanticAI agent.
- Business results return through `session.commentary.append` with the original delegation ID. Native speech chooses its delivery. A canceled or stale generation cannot return a business result or execute a new tool.
- The pipeline's VAD, local acoustic observer, ASR/TTS and cached acknowledgments do not compete with Live's ordinary conversation. They remain available on the comparison profile.

Live transcript fragments are **captions**, not proof of completed turns or audible words. They are labeled “Live caption · playback unverified.” The integration never turns native captions or RTP duration into `playback.progress`, heard history, callback authorization, or a guessed last-heard word.

For callback staging, the backend supplies the exact readback. The app asks the browser to mute native Live output and waits for its token-bound acknowledgment before sending that readback through the existing Qwen PCM player. Only the player's completed rendered-sample acknowledgment can complete the readback. Caller speech during an unfinished readback clears it. Native output is unblocked when caller speech resumes; captions alone never authorize a save. This verified readback can use a different voice from native Live. Callback listening and full end-to-end confirmation remain separate acceptance work.

The operator **Interrupt** control deterministically pauses native playback by closing WebRTC and closing the provider session; use **Resume microphone** to create a fresh Live connection. It does not attempt to infer an exact provider audio boundary. Native handling of conversational interruptions is model-controlled and still needs a listening pass. Disconnects never replay audio or rerun business tools automatically.

## Comparison and cost

Use the same inputs and business backend when comparing profiles. Export both sessions to keep provider/model attribution, tool outcomes and usage. Native WebRTC does not supply Cadence's per-phrase rendered acknowledgments. Pipeline EOS-to-render latency and native caption/packet arrival are different measurements; do not present them as comparable first-audible latency or percentiles.

`live_voice_seconds`, `live_voice_cost_usd`, `live_usage_reported` and `live_final_usage_confirmed` distinguish voice duration from backend token usage. Live usage is cumulative per native session and is accumulated across explicit resumes. The configured minute rate is an estimate; consult [current pricing](https://developers.openai.com/api/docs/pricing#live-session-duration). Qwen callback/comparison speech charges remain excluded from existing estimates. Initialization, provider billing and incomplete finalization must be reconciled against actual invoices; application limits are not an account spending cap.

## Verification

Offline tests cover private session creation, model allowlisting, error redaction, session-scoped provider choice, replay deduplication, backend-result routing, exact callback playback proof, voice-cost retention and late microphone-permission cancellation. They use labeled provider/browser fakes.

Real browser evidence is recorded separately in `evidence/gpt-live-browser.json`. It must establish an actual provider connection, caller and assistant captions, real delegated business lookup, incoming WebRTC audio, graceful closure, and the retained comparison route. A synthetic microphone or RTP decoding does not establish physical speaker audibility, nuanced human pauses/backchannels, voice preference, callback acceptance or a latency improvement.

Official contracts: [Live overview](https://developers.openai.com/api/docs/guides/live), [WebRTC](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live), [client delegation](https://developers.openai.com/api/docs/guides/live-delegation#configure-client-delegation), and [playback controls](https://developers.openai.com/api/docs/guides/voice-server-controls?api=live#control-playback-when-needed).
