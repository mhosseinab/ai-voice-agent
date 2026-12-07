#!/usr/bin/env bash
# Runs on the VPS. Credentials and application configuration stay on that host.
#
#   deploy-vps.sh deploy   ghcr.io/owner/image@sha256:<digest> /opt/cadence
#   deploy-vps.sh rollback /opt/cadence
#   deploy-vps.sh status   /opt/cadence
#   deploy-vps.sh logs     /opt/cadence [lines]
#
# One app container (one process, one admitted session). Before replacing it, the SQLite
# database is copied with SQLite's online backup API into <root>/backups (mode 700).
# If the new image does not become healthy, the previous image is started again.
set -euo pipefail
umask 077

usage() { sed -n 4,7p "$0" >&2; exit 2; }
(( $# >= 2 )) || usage
command=$1
if [[ $command == deploy ]]; then image=${2:-}; root=${3:-}; else image=""; root=$2; fi
if [[ ! "$root" =~ ^/[a-zA-Z0-9_/-]+$ || "$root" == / ]]; then
  echo 'An absolute deployment path with safe characters is required.' >&2; exit 2
fi
if [[ $command == deploy && ! "$image" =~ ^ghcr\.io/[a-z0-9._/-]+@sha256:[a-f0-9]{64}$ ]]; then
  echo 'An immutable GHCR sha256 image reference is required.' >&2; exit 2
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export CADENCE_DEPLOY_ROOT=$root
setting() { [[ -f $root/.env ]] && sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$root/.env" | tail -n1 | sed "s/^[\"']//; s/[\"'][[:space:]]*\$//" || true; }
compose() { CADENCE_IMAGE=$1 docker compose --project-name cadence-production --env-file "$root/.env" -f "$script_dir/compose.vps.yaml" "${@:2}"; }
port=$(setting CADENCE_HOST_PORT); port=${port:-8010}
live_image() { cat "$root/deployed-image" 2>/dev/null || true; }

ready() {  # any Cadence readiness JSON on the loopback port
  curl --fail --silent --show-error --max-time 10 "http://127.0.0.1:$port/health/ready" | grep -q '"mode"'
}

start() {  # start <image>: replace the container and wait for its health check
  compose "$1" up --detach --wait --wait-timeout 180 app && ready
}

backup() {
  local current stamp
  current=$(live_image); [[ -n $current ]] || return 0
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  mkdir -p "$root/backups"; chmod 700 "$root/backups"
  if compose "$current" exec -T app python -c "import sqlite3,pathlib
s=pathlib.Path('/data/cadence.sqlite3')
if s.exists():
    a=sqlite3.connect(s); b=sqlite3.connect('/data/predeploy-backup.sqlite3'); a.backup(b); b.close(); a.close()" \
    && compose "$current" cp app:/data/predeploy-backup.sqlite3 "$root/backups/cadence-$stamp.sqlite3" >/dev/null 2>&1; then
    chmod 600 "$root/backups/cadence-$stamp.sqlite3"
    echo "Database backed up to $root/backups/cadence-$stamp.sqlite3"
    ls -1t "$root"/backups/cadence-*.sqlite3 | tail -n +11 | xargs -r rm -f
  else
    echo 'No database to back up yet.'
  fi
}

record() {  # record <image>: remember the live image and the one before it
  local previous; previous=$(live_image)
  [[ -n $previous && $previous != "$1" ]] && printf '%s\n' "$previous" >"$root/previous-image"
  printf '%s\n' "$1" >"$root/deployed-image.tmp"; mv -- "$root/deployed-image.tmp" "$root/deployed-image"
  ln -sfn "$script_dir" "$root/current"
}

[[ -f $root/.env ]] || { echo "Missing private VPS file: $root/.env" >&2; exit 2; }
# Serialize CI and manual runs.
exec 9>"$root/deploy.lock"
flock -w 600 9

case $command in
  deploy)
    [[ -n $(setting VOICE_OPERATOR_TOKEN) ]] || { echo 'Set a long random VOICE_OPERATOR_TOKEN in .env before serving the console.' >&2; exit 2; }
    [[ $(setting VOICE_ALLOWED_ORIGINS) == *https://* ]] || { echo 'VOICE_ALLOWED_ORIGINS in .env must list the public origin, e.g. https://cadence.blublux.com' >&2; exit 2; }
    compose "$image" config --quiet
    compose "$image" pull app
    previous=$(live_image)
    backup
    if start "$image"; then
      record "$image"
      echo "Backend is ready: $image"
    else
      echo 'The new backend did not become healthy. Recent logs:' >&2
      compose "$image" logs --tail 60 app >&2 || true
      if [[ -n $previous ]]; then
        echo "Starting the previous image again: $previous" >&2
        start "$previous" && echo 'Back on the previous image.' >&2
      fi
      exit 1
    fi
    ;;
  rollback)
    target=$(cat "$root/previous-image" 2>/dev/null || true)
    [[ -n $target ]] || { echo 'No previous image is recorded.' >&2; exit 1; }
    backup
    start "$target" || { echo 'The previous image did not become healthy.' >&2; exit 1; }
    current=$(live_image)
    printf '%s\n' "$target" >"$root/deployed-image"; printf '%s\n' "$current" >"$root/previous-image"
    echo "Rolled back to $target"
    ;;
  status)
    [[ -n $(live_image) ]] || { echo 'Nothing is deployed yet.'; exit 0; }
    echo "Live image:     $(live_image)"
    echo "Previous image: $(cat "$root/previous-image" 2>/dev/null || echo none)"
    compose "$(live_image)" ps app
    if ready; then echo "Readiness: answering on 127.0.0.1:$port"; else echo "Readiness: NOT answering on 127.0.0.1:$port"; fi
    ;;
  logs)
    [[ -n $(live_image) ]] || { echo 'Nothing is deployed yet.' >&2; exit 1; }
    compose "$(live_image)" logs --tail "${3:-200}" app
    ;;
  *) usage ;;
esac
