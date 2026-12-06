#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ ! -f apps/dashboard/dist/index.html ]]; then
  npm ci
  npm run build --workspace @cadence/dashboard
fi
if [[ ! -x .venv/bin/python ]]; then
  uv sync --locked
fi
export PYTHONPATH="$PWD/apps/agent${PYTHONPATH:+:$PYTHONPATH}"
preview_host=127.0.0.1
preview_port="${PORT:-8000}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) preview_host="$2"; shift 2 ;;
    --port) preview_port="$2"; shift 2 ;;
    --strictPort) shift ;;
    *) echo "Unknown preview option: $1" >&2; exit 2 ;;
  esac
done
export VOICE_ALLOWED_ORIGINS="${VOICE_ALLOWED_ORIGINS:-http://localhost:$preview_port,http://127.0.0.1:$preview_port}"
exec .venv/bin/python -m uvicorn voice_agent.main:app --host "$preview_host" --port "$preview_port" --workers 1 --no-access-log --ws-max-size 32768 --ws-max-queue 16
