# Deploying to your own server (manual, on demand)

`tools/deploy.sh` runs **on your machine** and deploys the committed `HEAD` to a server you can reach with `ssh`. The default host is `surasel`, meaning whatever your `~/.ssh/config` calls that.

It deploys the hosted-voice setup (GPT-Live / Qwen): one `app` container, no GPU, and one conversation at a time. The legacy GPU `speech` worker is not started.

## One-time server setup

1. Docker Engine with the Compose v2 plugin, usable by your SSH user without `sudo` (`docker info` must work). The script checks this and stops; it never installs anything.
2. Create the private configuration. It lives only on the server and is never uploaded:

   ```bash
   ssh surasel
   mkdir -p ~/cadence/shared && chmod 700 ~/cadence/shared
   nano ~/cadence/shared/.env      # start from .env.example in this repository
   chmod 600 ~/cadence/shared/.env
   ```

   For live voice set at least `VOICE_MODE=live`, a long random `VOICE_OPERATOR_TOKEN` and the provider keys (see [GPT-Live](../../docs/gpt-live.md) and [Qwen](../../docs/qwen-eu.md)). Leave `VOICE_MODE=demo` for a sample-only server. If you serve it on a domain, add that origin to `VOICE_ALLOWED_ORIGINS` and set `VOICE_PUBLIC_BASE_URL`.

## Deploy

```bash
bash tools/deploy.sh          # or: task deploy
```

It refuses uncommitted changes (`--allow-dirty` overrides), runs the offline checks (`--skip-checks` skips them) and asks before restarting (`--yes` skips the question). Then it:

1. Builds the existing allowlisted, secret-free bundle (`tools/vast_bundle.py`), uploads it to `~/cadence/incoming/` and verifies its SHA-256 on the server.
2. Extracts it to `~/cadence/releases/<UTC time>-<commit>` and links `shared/.env` into it.
3. Backs up the live SQLite database with SQLite's online backup to `~/cadence/shared/backups/` (mode 600; these files contain callback requests).
4. Builds the image `cadence-app:<release>`, restarts the `app` container and waits for its health check.
5. If the new release is healthy, it becomes `~/cadence/current`. If not, the logs are printed and the previous release is restarted from its kept image, with no rebuild.

The last five releases, images and backups are kept. Sessions, callbacks and configuration survive deploys in the Docker volume `cadence_session-data`. Restarting ends any active conversation.

## Day to day

```bash
bash tools/deploy.sh --status      # live release, kept releases, container health
bash tools/deploy.sh --logs 300    # recent app logs
bash tools/deploy.sh --rollback    # previous release back live (no rebuild)
bash tools/deploy.sh --host other  # another SSH host
```

## Opening the dashboard

The app listens only on the server's `127.0.0.1:8000`. Use a tunnel:

```bash
ssh -N -L 8000:127.0.0.1:8000 surasel
```

then open http://localhost:8000 and sign in with the operator token. Over the tunnel the browser treats the page as `localhost`, so the microphone works without HTTPS.

For a public HTTPS address, run Caddy on the server with [`deploy/Caddyfile`](../Caddyfile) (`CADENCE_DOMAIN=your.domain caddy run --config deploy/Caddyfile`) and add `https://your.domain` to `VOICE_ALLOWED_ORIGINS`. Exposing the console publicly relies on the operator token; keep it long and private.
