#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
uv sync --locked
# Rebuild when there is no build yet or any dashboard input is newer than it,
# so a pulled change is never hidden behind a stale build.
dist=apps/dashboard/dist/index.html
if [[ ! -f $dist ]] || [[ -n $(find apps/dashboard/src apps/dashboard/index.html apps/dashboard/package.json apps/dashboard/vite.config.ts package-lock.json -newer "$dist" -print -quit 2>/dev/null) ]]; then
  if [[ ! -d node_modules ]] || [[ package-lock.json -nt node_modules ]]; then npm ci; fi
  npm run build --workspace @cadence/dashboard
fi
export PYTHONPATH="$PWD/apps/agent${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/python -m uvicorn voice_agent.main:app --host 127.0.0.1 --port "${PORT:-8000}" --workers 1 --no-access-log --ws-max-size 32768 --ws-max-queue 16
