#!/usr/bin/env bash
# Compatibility entry point; implementation lives in tools/.
set -euo pipefail
exec bash "$(dirname "${BASH_SOURCE[0]}")/../tools/preview.sh" "$@"
