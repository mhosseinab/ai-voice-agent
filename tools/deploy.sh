#!/usr/bin/env bash
# Operate the production backend on demand, from your own machine.
#
#   bash tools/deploy.sh             deploy the current main: runs the "Deploy backend" workflow and follows it
#   bash tools/deploy.sh --status    live image, previous image, container and readiness on the server
#   bash tools/deploy.sh --logs [N]  last N app log lines (default 200)
#   bash tools/deploy.sh --rollback  start the previous image again (no rebuild)
#   bash tools/deploy.sh --caddy     print the Caddy site file to install on the server
#
# Options: --host NAME (default $CADENCE_DEPLOY_HOST or "surasel", any ~/.ssh/config name),
#          --path DIR (default $CADENCE_DEPLOY_PATH or /opt/cadence), --yes.
# Deploys always go through CI: GitHub builds one image, pushes it to GHCR and the server pulls
# that exact digest. Nothing is built on the server and no secret leaves it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

HOST=${CADENCE_DEPLOY_HOST:-surasel}
ROOT=${CADENCE_DEPLOY_PATH:-/opt/cadence}
SSH=${CADENCE_SSH:-ssh}
GH=${CADENCE_GH:-gh}
ACTION=deploy YES=0 LINES=200
while (($#)); do
  case $1 in
    --host) HOST=${2:?--host needs a name}; shift ;;
    --path) ROOT=${2:?--path needs a directory}; shift ;;
    --status) ACTION=status ;;
    --logs) ACTION=logs; if [[ ${2:-} =~ ^[0-9]+$ ]]; then LINES=$2; shift; fi ;;
    --rollback) ACTION=rollback ;;
    --caddy) ACTION=caddy ;;
    --yes|-y) YES=1 ;;
    -h|--help) sed -n 2,14p "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done
[[ $ROOT =~ ^/[a-zA-Z0-9_/-]+$ && $ROOT != / ]] || { echo "--path must be an absolute path with safe characters." >&2; exit 2; }

server() {  # server <command> [args]: the deploy-vps.sh of the live release
  local quoted; printf -v quoted ' %q' "$@"
  "$SSH" "$HOST" "test -x '$ROOT/current/deploy-vps.sh' || { echo 'Nothing has been deployed to $ROOT yet.' >&2; exit 1; }; bash '$ROOT/current/deploy-vps.sh'$quoted"
}
confirm() {
  ((YES)) && return 0
  read -r -p "$1 [y/N] " answer
  [[ $answer == [yY]* ]] || { echo "Cancelled."; exit 1; }
}

case $ACTION in
  status) server status "$ROOT" ;;
  logs) server logs "$ROOT" "$LINES" ;;
  rollback) confirm "Start the previous backend image on $HOST? Any active conversation ends."; server rollback "$ROOT" ;;
  caddy)
    echo "# Install on $HOST as /etc/caddy/sites-enabled/cadence.caddy, then reload Caddy."
    cat deploy/caddy/cadence.caddy ;;
  deploy)
    command -v "$GH" >/dev/null || { echo "Install the GitHub CLI (gh) and run 'gh auth login' to trigger deploys." >&2; exit 1; }
    sha=$("$GH" api "repos/{owner}/{repo}/git/ref/heads/main" --jq .object.sha)
    echo "→ main is at ${sha:0:10}. The workflow deploys it only if CI passed for that commit."
    confirm "Deploy main to production? Any active conversation ends."
    "$GH" workflow run deploy-backend.yml --ref main
    sleep 5
    run=$("$GH" run list --workflow deploy-backend.yml --branch main --event workflow_dispatch --limit 1 --json databaseId --jq '.[0].databaseId')
    echo "→ Following run $run (approve it in GitHub if the backend-production environment asks)"
    "$GH" run watch "$run" --exit-status
    echo "✓ Deployed. Check it with: bash tools/deploy.sh --status"
    ;;
esac
