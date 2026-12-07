# Production deployment (surasel)

Cadence runs on the same server as evidence-lab, behind that server's host Caddy, and is deployed the same way: CI checks the commit, GitHub Actions builds **one** image, pushes it to GHCR, and the server pulls that exact digest over a verified SSH connection. Nothing is built on the server, and secrets never leave it. The dashboard and API share one origin, `https://cadence.blublux.com`. That name is an assumption; change it in `deploy/caddy/cadence.caddy` and the `.env` below.

| Piece | File |
| --- | --- |
| Lint, tests, build on every PR and on `main` | `.github/workflows/ci.yml` |
| Build → GHCR → SSH deploy after CI passes on `main`, or on demand | `.github/workflows/deploy-app.yml` ("Deploy app": one image with the dashboard and API) |
| What runs on the server | `deploy/compose.vps.yaml`, `deploy/deploy-vps.sh` |
| Host Caddy site | `deploy/caddy/cadence.caddy` |
| On-demand deploy, status, logs, rollback from your machine | `tools/deploy.sh` (`task deploy`) |

## One-time setup

**DNS.** Point `cadence.blublux.com` at the server.

**Server** (an administrator, once):

```bash
sudo install -d -m 700 -o "$USER" /opt/cadence
nano /opt/cadence/.env && chmod 600 /opt/cadence/.env
sudo cp cadence.caddy /etc/caddy/sites-enabled/cadence.caddy   # from: bash tools/deploy.sh --caddy
sudo systemctl reload caddy
```

`/opt/cadence/.env` starts from `.env.example` and must contain at least:

```bash
VOICE_MODE=live
VOICE_OPERATOR_TOKEN=<long random secret>
VOICE_ALLOWED_ORIGINS=https://cadence.blublux.com
VOICE_PUBLIC_BASE_URL=https://cadence.blublux.com
CADENCE_HOST_PORT=8010          # evidence-lab already uses 8000
# plus the GPT-Live / Qwen provider keys (docs/gpt-live.md, docs/qwen-eu.md)
```

The deploy refuses to continue without an operator token or with `VOICE_ALLOWED_ORIGINS` missing an `https://` origin.

**GitHub** (repository settings, once):

- Environment `production`, ideally with required reviewers so each deploy waits for approval. Add the secrets below to this environment (or as repository secrets).
- Secrets `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, `VPS_KNOWN_HOSTS`: the same values as evidence-lab if the same deploy user is used. Optional variables `VPS_PORT` (default 22) and `VPS_DEPLOY_PATH` (default `/opt/cadence`).
- GHCR: after the first image is published, make the `ai-voice-agent` package public (the repository is public), or run `docker login ghcr.io` once on the server with a read-only token. Otherwise the server cannot pull it.

## Deploying

Merging to `main` deploys automatically once CI passes (and the environment is approved). To deploy the current `main` on demand and follow it:

```bash
bash tools/deploy.sh          # needs the GitHub CLI: gh auth login
```

Each deploy on the server: validates the digest and paths, takes a lock, pulls the image, backs up SQLite with the online backup API to `/opt/cadence/backups` (last 10 kept, mode 600), restarts the single `app` container and waits for its health check and readiness. If the new image is unhealthy, the previous image is started again and the run fails.

## Day to day

```bash
bash tools/deploy.sh --status     # live/previous image, container, readiness
bash tools/deploy.sh --logs 300
bash tools/deploy.sh --rollback   # previous image again, no rebuild
```

Sessions, callbacks and agent settings persist in the Docker volume `cadence-production_session-data`. Restarting ends any active conversation. Twilio webhooks, if enabled, use the same public origin (`VOICE_PUBLIC_BASE_URL`).
