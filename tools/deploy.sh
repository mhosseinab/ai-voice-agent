#!/usr/bin/env bash
# Deploy Cadence to a server over SSH, on demand, from your own machine.
#
#   bash tools/deploy.sh                 deploy the committed HEAD to "surasel"
#   bash tools/deploy.sh --status        show what is live
#   bash tools/deploy.sh --logs [N]      show the last N app log lines (default 200)
#   bash tools/deploy.sh --rollback      put the previous release back live
#
# Options: --host NAME (default $CADENCE_DEPLOY_HOST or "surasel"), --skip-checks,
#          --allow-dirty, --yes (do not ask before restarting the app).
# The host is any name your ~/.ssh/config understands. Secrets stay in the server's
# ~/cadence/shared/.env and are never uploaded; the bundle excludes .env files.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

HOST=${CADENCE_DEPLOY_HOST:-surasel}
SSH=${CADENCE_SSH:-ssh}
SCP=${CADENCE_SCP:-scp}
ACTION=deploy CHECKS=1 DIRTY=0 YES=0 ARG=""
while (($#)); do
  case $1 in
    --host) HOST=${2:?--host needs a name}; shift ;;
    --status) ACTION=status ;;
    --logs) ACTION=logs; [[ ${2:-} =~ ^[0-9]+$ ]] && { ARG=$2; shift; } ;;
    --rollback) ACTION=rollback ;;
    --skip-checks) CHECKS=0 ;;
    --allow-dirty) DIRTY=1 ;;
    --yes|-y) YES=1 ;;
    -h|--help) sed -n 2,13p "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

remote() {  # remote <command> [args...]: stream the server script; arguments are quoted
  local quoted; printf -v quoted ' %q' "$@"
  # shellcheck disable=SC2029
  "$SSH" "$HOST" "bash -s --$quoted" < tools/deploy_remote.sh
}
confirm() {
  ((YES)) && return 0
  read -r -p "$1 [y/N] " answer
  [[ $answer == [yY]* ]] || { echo "Cancelled."; exit 1; }
}

case $ACTION in
  status|logs) remote "$ACTION" ${ARG:+"$ARG"}; exit ;;
  rollback) confirm "Switch $HOST back to the previous release? Any active conversation ends."; remote rollback; exit ;;
esac

echo "→ Deploying to $HOST"
if ((!DIRTY)) && [[ -n $(git status --porcelain) ]]; then
  echo "Your working tree has uncommitted changes. Commit them (or pass --allow-dirty) so the deployed release matches a commit." >&2
  exit 1
fi
SHA=$(git rev-parse --short=10 HEAD)
SUFFIX=""; ((DIRTY)) && [[ -n $(git status --porcelain) ]] && SUFFIX=-dirty
RELEASE="$(date -u +%Y%m%dT%H%M%SZ)-$SHA$SUFFIX"

if ((CHECKS)); then
  echo "→ Running offline checks (skip with --skip-checks)"
  .venv/bin/python -m pytest -q
  .venv/bin/python -m ruff check apps/agent apps/speech/speech_worker tools scripts tests
  npm test --workspace @cadence/dashboard --silent
fi

WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
BUNDLE="$WORK/cadence-$RELEASE.tar.gz"
DIGEST=$(python3 tools/vast_bundle.py --output "$BUNDLE" | cut -d' ' -f1)
echo "→ Bundle $RELEASE ($(du -h "$BUNDLE" | cut -f1), sha256 ${DIGEST:0:12}…); no .env or databases included"

confirm "Upload and restart Cadence on $HOST? Any active conversation ends."
# Paths are relative to the SSH user's home directory, where the server script keeps ~/cadence.
"$SSH" "$HOST" 'mkdir -p cadence/incoming'
"$SCP" -q "$BUNDLE" "$HOST:cadence/incoming/"
remote deploy "cadence/incoming/$(basename "$BUNDLE")" "$RELEASE" "$DIGEST"

cat <<EOF

✓ $RELEASE is live on $HOST (bound to 127.0.0.1:8000 on the server).
  Open it through a tunnel:   ssh -N -L 8000:127.0.0.1:8000 $HOST   then http://localhost:8000
  Status / logs / rollback:   bash tools/deploy.sh --status | --logs | --rollback
EOF
