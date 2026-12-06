#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
uv sync --locked
if [[ ! -f apps/dashboard/dist/index.html ]]; then
  npm ci
  npm run build --workspace @cadence/dashboard
fi
export PYTHONPATH="$PWD/apps/agent${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/python -m uvicorn voice_agent.main:app --host 127.0.0.1 --port "${PORT:-8000}" --workers 1 --no-access-log --ws-max-size 32768 --ws-max-queue 16
