#!/usr/bin/env bash
# Inspect only: no installs, container starts, downloads, API calls or rentals.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
fail() { echo "FAIL: $*" >&2; exit 1; }

[[ -r /etc/os-release ]] || fail "Cannot identify the operating system"
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 22.04 ]] || fail "Expected the Ubuntu 22.04 VM template"
[[ "$(uname -m)" == x86_64 ]] || fail "Expected an x86_64 host"
for tool in docker nvidia-smi python3; do
  command -v "$tool" >/dev/null || fail "Missing $tool; see deploy/vast-ai/README.md"
done
docker info >/dev/null 2>&1 || fail "Docker daemon is unavailable to this SSH user"
docker compose version
gpu_rows="$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits)"
[[ "$gpu_rows" != *$'\n'* ]] || fail "This pilot requires exactly one exposed GPU"
IFS=, read -r gpu_name gpu_memory <<< "$gpu_rows"
[[ "$gpu_name" == *'RTX 4090'* ]] || fail "Expected an RTX 4090"
[[ "$gpu_memory" =~ ^[[:space:]]*[0-9]+[[:space:]]*$ ]] || fail "Cannot read GPU memory"
(( gpu_memory >= 23000 )) || fail "Expected approximately 24 GB of VRAM"
mem_kib="$(awk '/MemTotal:/ { print $2 }' /proc/meminfo)"
(( mem_kib >= 32000000 )) || fail "At least 32 GB of system RAM is required for the prepared pilot"
free_kib="$(df -Pk . | awk 'END { print $4 }')"
(( free_kib >= 60 * 1024 * 1024 )) || fail "Keep at least 60 GiB free for images, build layers and model cache"
echo "PASS: host prerequisites; verify CUDA inside the built speech image before startup."
echo "This check does not prove model loading, provider access, latency or rental reliability."
