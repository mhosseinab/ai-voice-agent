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
bash tools/deploy.sh --caddy      # Caddy site block for this server
bash tools/deploy.sh --host other  # another SSH host
```

## Publishing it through your existing Caddy

`surasel` already runs Caddy for other services, so the deploy script never edits Caddy's configuration. It gives you the block to add and checks that the public address works.

1. Point a DNS name at the server, e.g. `cadence.example.com`.
2. Add to `~/cadence/shared/.env`:

   ```bash
   CADENCE_DOMAIN=cadence.example.com
   VOICE_ALLOWED_ORIGINS=https://cadence.example.com
   VOICE_PUBLIC_BASE_URL=https://cadence.example.com
   # Only if port 8000 is already used on the server:
   CADENCE_HOST_PORT=8010
   # Only if Caddy runs in a Docker container: the network it is on (docker network ls)
   CADENCE_CADDY_NETWORK=web
   ```

   A deploy refuses to continue if `VOICE_ALLOWED_ORIGINS` lacks `https://<domain>` (the dashboard's requests would be refused) or if `VOICE_OPERATOR_TOKEN` is empty.
3. Print the exact site block for this setup:

   ```bash
   bash tools/deploy.sh --caddy
   ```

   Caddy installed on the host proxies to `127.0.0.1:<port>`. Caddy in Docker joins the app on `CADENCE_CADDY_NETWORK` and proxies to `cadence:8000`. WebSockets need no extra options.
4. Add the block to your Caddyfile and reload Caddy the way you normally do, e.g. `sudo systemctl reload caddy` or `docker exec <caddy> caddy reload --config /etc/caddy/Caddyfile`. Caddy obtains the certificate itself.

After each deploy the script requests `https://<domain>/health/ready` from your machine and tells you whether the public address reaches Cadence.

The console is then reachable on the internet and is protected by the operator token. Keep the token long and private. Caddy's `basic_auth` or an IP allowlist can add a second gate in front of it.

## Without a domain

The app always listens on the server's `127.0.0.1:<port>`, so a tunnel works too:

```bash
ssh -N -L 8000:127.0.0.1:8000 surasel
```

Then open http://localhost:8000. The browser treats it as `localhost`, so the microphone works without HTTPS.
