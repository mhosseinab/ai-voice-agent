# Operator console: knowledge, agent behavior and going live

The dashboard is organized for non-technical operators:

| Page | What it is for |
| --- | --- |
| **Voice lab** | Talk to **Your draft** or the **Live version** before callers hear a change. **Voice engine** switches between GPT-Live and Qwen (remembered in this browser); **Language** picks Farsi or English for that test only, without changing saved settings. Qwen is English-only, so Farsi is disabled while Qwen is selected. Shows reply speed, its breakdown and the estimated session cost with this month's tracked spend against the project budget. |
| **Conversations** | Every saved conversation. **Needs a look** lists calls where the agent didn't know an answer, an action failed or the call was cut short. **Add the answer** teaches the agent; **Not needed** marks the call handled. Transcripts and per-call summaries come from saved events; audio is never stored, so there is no playback. |
| **Knowledge** | Business name, opening hours and up to eight documents (10,000 characters in total). Upload Word (`.docx`), PDF (text layer only), `.txt`, `.md`, `.json` or `.csv`, or write text directly. Local checks flag a missing name or hours, very short or duplicate documents and a nearly full budget. |
| **Agent** | Language (Farsi/English), manner (Brief / Friendly / Detailed), reply timing (Patient / Balanced / Quick), voice and extra instructions. |
| **Advanced settings** | Voice engine and model, speaker check, version history with **Switch back**, operator sign-in, controlled phone tests, system readiness and raw diagnostics. |

## Draft, test, go live

Every edit in Knowledge and Agent is saved automatically as one server-side draft. Callers, phone sessions and Voice lab tests of the **Live version** never see it. A Voice lab test of **Your draft** applies the draft to that one session; the live version is restored as soon as it ends.

**Review & go live** (sidebar) lists the changes in plain words and publishes them as the next version. Publishing, switching back and saving through the legacy route are blocked while a conversation is active. Each published version is kept, including the starting defaults, and **Advanced settings → Versions → Switch back** republishes the previous one as a new version while keeping any working draft.

## How choices map to the runtime

- **Manner** adds a short style preference to the operator instructions (Friendly adds nothing). Application business-tool rules, exact callback readback and confirmation, and the selected language remain mandatory.
- **Reply timing** changes the pipeline's end-of-turn silence relative to `VOICE_VAD_STOP_SECONDS`: Patient +0.3 s, Balanced unchanged, Quick −0.2 s, bounded to 0.2–2.0 s. GPT-Live manages its own turn timing, which the Agent page says.
- **Voice** selects the GPT-Live output voice. The Qwen pipeline keeps its language-matched voice. There is no in-panel preview; listen in the Voice lab.
- **Opening hours** become the `hours` business topic. Documents and hours together replace the starter (sample) business file; removing both restores `VOICE_BUSINESS_PATH`, whose default remains labeled sample data.
- **Add the answer** appends `Q: …` / `A: …` to the "Answers to caller questions" document. The business lookup returns that answer only when a later question matches exactly; partial matches stay unknown. Live models also receive all documents as overview context.

## Storage and limits

Configuration, draft, version history and review marks live in the existing local SQLite database. Each session records the configuration revision, whether it tested the draft, manner, reply timing, business identity and document titles. Configuration responses use `Cache-Control: no-store`; credentials are never included. The business-tool ledger can contain document contents when an overview is read; exports retain that normal evidence.

Offline tests and sample mode exercise these flows with typed text and labeled fakes. They do not establish voice quality, provider access or live latency for the new manner, timing or voice choices; those require an explicitly initiated listening pass.
