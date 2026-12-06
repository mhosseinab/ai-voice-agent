#!/usr/bin/env bash
# Server side of tools/deploy.sh. Streamed over SSH; never run with secrets in arguments.
#
# Layout under $BASE (default ~/cadence):
#   shared/.env          private configuration, created once by the operator (never uploaded)
#   shared/backups/      SQLite backups taken before each deploy (customer data: mode 700)
#   releases/<release>/  extracted, immutable release bundles
#   current -> releases/<release>
#
# Only the hosted-voice `app` service runs. One process, one admitted session, as the pilot requires.
set -euo pipefail

command=${1:?command}
BASE=$HOME/cadence
cd "$HOME"
KEEP=${CADENCE_KEEP_RELEASES:-5}
HEALTH_SECONDS=${CADENCE_HEALTH_SECONDS:-180}
PROJECT=cadence

say() { printf '  [server] %s\n' "$*"; }
fail() { printf '  [server] ERROR: %s\n' "$*" >&2; exit 1; }

compose() {  # compose <release> <args...>
  local release=$1; shift
  (cd "$BASE/releases/$release" && CADENCE_RELEASE=$release docker compose -p "$PROJECT" \
    -f compose.yaml -f deploy/compose.server.yaml "$@")
}

current_release() { [[ -L $BASE/current ]] && basename "$(readlink "$BASE/current")" || true; }

previous_release() {  # newest release older than the given one
  local skip=$1
  ls -1 "$BASE/releases" 2>/dev/null | sort -r | grep -vx "$skip" | head -n1 || true
}

wait_healthy() {
  local release=$1 waited=0 id status
  while (( waited < HEALTH_SECONDS )); do
    id=$(compose "$release" ps -q app 2>/dev/null || true)
    if [[ -n $id ]]; then
      status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || echo unknown)
      [[ $status == healthy ]] && return 0
      [[ $status == exited || $status == dead ]] && return 1
    fi
    sleep 3; waited=$((waited + 3))
  done
  return 1
}

preflight() {
  command -v docker >/dev/null || fail "Docker is not installed. Install Docker Engine with the Compose plugin, then retry."
  docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is missing (docker compose). Install the compose plugin, then retry."
  docker info >/dev/null 2>&1 || fail "This user cannot reach the Docker daemon. Add it to the docker group or run the daemon, then retry."
  mkdir -p "$BASE/releases" "$BASE/shared/backups" "$BASE/incoming"
  chmod 700 "$BASE/shared" "$BASE/shared/backups"
}

backup_database() {  # consistent online copy via SQLite's backup API, kept on the server only
  local release=$1 stamp
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  if [[ -z $(compose "$release" ps -q app 2>/dev/null || true) ]]; then say "No running app to back up."; return 0; fi
  if compose "$release" exec -T app python -c "import sqlite3,pathlib
s=pathlib.Path('/data/cadence.sqlite3')
if s.exists():
    src=sqlite3.connect(s); dst=sqlite3.connect('/data/predeploy-backup.sqlite3'); src.backup(dst); dst.close(); src.close()" \
    && compose "$release" cp app:/data/predeploy-backup.sqlite3 "$BASE/shared/backups/cadence-$stamp.sqlite3" >/dev/null 2>&1; then
    chmod 600 "$BASE/shared/backups/cadence-$stamp.sqlite3"
    say "Database backed up to shared/backups/cadence-$stamp.sqlite3"
    ls -1t "$BASE"/shared/backups/cadence-*.sqlite3 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
  else
    say "No database to back up yet (or backup skipped)."
  fi
}

activate() {  # activate <release> [--no-build]
  local release=$1 build=${2:-}
  ln -sfn "$BASE/shared/.env" "$BASE/releases/$release/.env"
  if [[ $build != --no-build ]]; then
    say "Building image cadence-app:$release (first build takes several minutes)…"
    compose "$release" build app
  fi
  say "Starting $release…"
  compose "$release" up -d --no-build --remove-orphans app
  wait_healthy "$release"
}

prune() {
  local keep_current
  keep_current=$(current_release)
  ls -1 "$BASE/releases" | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do
    [[ $old == "$keep_current" ]] && continue
    rm -rf "${BASE:?}/releases/$old"
    docker image rm "cadence-app:$old" >/dev/null 2>&1 || true
    say "Removed old release $old"
  done
  rm -f "$BASE"/incoming/*.tar.gz
}

case $command in
  deploy)
    bundle=${2:?bundle} release=${3:?release} digest=${4:?sha256}
    preflight
    if [[ ! -f $BASE/shared/.env ]]; then
      fail "Missing $BASE/shared/.env. Create it once on the server (start from .env.example in the release bundle), set VOICE_MODE, VOICE_OPERATOR_TOKEN and provider keys, chmod 600 it, then deploy again."
    fi
    chmod 600 "$BASE/shared/.env"
    actual=$(sha256sum "$bundle" | cut -d' ' -f1)
    [[ $actual == "$digest" ]] || fail "Upload checksum mismatch (expected $digest, got $actual). Nothing was changed."
    [[ -e $BASE/releases/$release ]] && fail "Release $release already exists on the server. Commit a change or use --rollback."
    mkdir "$BASE/releases/$release"
    tar -xzf "$bundle" -C "$BASE/releases/$release"
    printf '%s\n' "$release" > "$BASE/releases/$release/DEPLOYED_RELEASE"
    previous=$(current_release)
    if [[ -n $previous ]]; then backup_database "$previous"; fi
    if activate "$release"; then
      ln -sfn "$BASE/releases/$release" "$BASE/current"
      say "Release $release is healthy and live."
      prune
    else
      say "Release $release did not become healthy. Recent logs:"
      compose "$release" logs --tail 60 app || true
      if [[ -n $previous ]]; then
        say "Switching back to $previous…"
        activate "$previous" --no-build && say "Back on $previous." || say "Previous release is not healthy either; check the logs."
      fi
      exit 1
    fi
    ;;
  rollback)
    preflight
    live=$(current_release)
    [[ -n $live ]] || fail "Nothing is deployed yet."
    target=${2:-$(previous_release "$live")}
    [[ -n $target && -d $BASE/releases/$target ]] || fail "No earlier release is kept on the server."
    backup_database "$live"
    if activate "$target" --no-build; then
      ln -sfn "$BASE/releases/$target" "$BASE/current"
      say "Rolled back from $live to $target."
    else
      fail "Release $target did not become healthy. Run with --logs to inspect."
    fi
    ;;
  status)
    live=$(current_release)
    [[ -n $live ]] || { say "Nothing is deployed yet."; exit 0; }
    say "Live release: $live"
    say "Kept releases: $(ls -1 "$BASE/releases" | sort -r | tr '\n' ' ')"
    compose "$live" ps app
    ;;
  logs)
    live=$(current_release)
    [[ -n $live ]] || fail "Nothing is deployed yet."
    compose "$live" logs --tail "${2:-200}" app
    ;;
  *) fail "Unknown command: $command" ;;
esac
