# Cadence dashboard

React + TypeScript + Vite, with a local shadcn-style Button built from Radix Slot and class-variance-authority. Icons and variable fonts are bundled; rendering does not require a third-party font CDN.

Run from the repository root (see [monorepo guide](../../docs/monorepo.md)):

```sh
npm ci
npm run dev --workspace @cadence/dashboard
```

The development server listens on `http://localhost:5173` and proxies REST/WebSocket traffic to `http://127.0.0.1:8000`. Add the exact browser origin to the application's allowed origins. The production build is served by FastAPI on the same origin.

```sh
npm run build --workspace @cadence/dashboard
npm test --workspace @cadence/dashboard
```

## What is implemented

- Dashboard: session controls, transcript with generated/played/interrupted states, audio-decision evidence, tool activity, latency/cost cards, typed summary, session list and JSON export.
- Auth: operator-token exchange for an HttpOnly cookie; session credentials sent in WebSocket subprotocols. No credentials are stored in localStorage or query strings.
- Audio: AudioWorklet capture, 48-tap low-pass resampling to 16 kHz mono PCM16, 20ms input packets, output playback resampling to the actual AudioContext rate, 120ms initial buffer, and a two-second queue safety limit.
- Interruption: generation/sequence/sample-offset guards; local playback clears immediately. Playback acknowledgments originate from rendered samples, not from estimated text lengths.
- Disconnects: capture stops; event replay resumes from the last sequence; microphone restart is explicit. Audio is never replayed.
- Demo: explicit deterministic text simulation supplied by the backend. It does not request microphone access, synthesize speech, or fabricate fallback data when the server is offline.
- Telephony: read-only server configuration, exact allowlist selection, explicit outbound call consent, stable dial idempotency key, active inbound/outbound monitoring over the event socket only.

The displayed end-of-speech latency is the server's time to receiving a playback acknowledgment. It includes the return network path. It is not an exact acoustic measurement. Actual audio hardware, echo cancellation, GPU models, and provider calls require the live-host acceptance run.

The test suite checks protocol byte order/bounds, stale/duplicate/offset rejection, event replay, interrupted heard history, late decisions, capture rate and anti-alias filtering, rendered playback completion, generation clearing, and playback overflow.
