#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
uv sync --locked
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check apps/agent apps/speech/speech_worker tools scripts tests
npm ci
npm test --workspace @cadence/dashboard
npm run build --workspace @cadence/dashboard
