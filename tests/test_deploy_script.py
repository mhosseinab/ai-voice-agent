"""tools/deploy.sh end to end against LABELED FAKES of ssh, scp and docker.

The fakes run the server half locally in a temporary home directory. This proves the
release/rollback/backup bookkeeping and the safety refusals; it does not prove a real
Docker build, the remote host's setup, or network access.
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAKE_SSH = """#!/usr/bin/env bash
# fake ssh: run the remote command locally in the fake server home
host=$1; shift
cd "$HOME" && exec bash -c "$*"
"""
FAKE_SCP = """#!/usr/bin/env bash
# fake scp: copy into the fake server home
[[ $1 == -q ]] && shift
cp "$1" "$HOME/${2#*:}"
"""
FAKE_DOCKER = """#!/usr/bin/env bash
# fake docker: log calls; health comes from FAKE_HEALTH_<release> or FAKE_HEALTH
echo "CADENCE_RELEASE=${CADENCE_RELEASE:-} $*" >> "$FAKE_LOG"
case "$1 $2" in
  "compose version"|"info "*|"info") exit 0 ;;
esac
if [[ $1 == info ]]; then exit 0; fi
if [[ $1 == compose ]]; then
  args="$*"
  if [[ $args == *" ps -q app"* ]]; then
    [[ -f $HOME/running ]] && cat "$HOME/running"; exit 0
  fi
  if [[ $args == *" up -d "* ]]; then echo "cid-$CADENCE_RELEASE" > "$HOME/running"; exit 0; fi
  if [[ $args == *" cp app:"* ]]; then touch "${@: -1}"; exit 0; fi
  exit 0
fi
if [[ $1 == network ]]; then [[ -n ${FAKE_NO_NETWORK:-} ]] && exit 1; exit 0; fi
if [[ $1 == inspect ]]; then
  release=${@: -1}; release=${release#cid-}
  var="FAKE_HEALTH_${release//[-]/_}"
  echo "${!var:-${FAKE_HEALTH:-healthy}}"; exit 0
fi
exit 0
"""


@pytest.fixture
def env(tmp_path):
    bin_dir, home = tmp_path / 'bin', tmp_path / 'server-home'
    bin_dir.mkdir(); home.mkdir()
    for name, body in (('fake-ssh', FAKE_SSH), ('fake-scp', FAKE_SCP), ('docker', FAKE_DOCKER)):
        path = bin_dir / name
        path.write_text(body); path.chmod(0o755)
    return {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'HOME': str(home),
            'CADENCE_SSH': 'fake-ssh', 'CADENCE_SCP': 'fake-scp', 'FAKE_LOG': str(tmp_path / 'docker.log'),
            'CADENCE_HEALTH_SECONDS': '6', 'CADENCE_KEEP_RELEASES': '2'}


def deploy(env, *args, check=True):
    result = subprocess.run(['bash', 'tools/deploy.sh', '--host', 'fake', '--skip-checks', '--allow-dirty', '--yes', *args],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    result.out = result.stdout + result.stderr  # server lines are streamed to stderr
    return result


def releases(env):
    return sorted(os.listdir(Path(env['HOME']) / 'cadence' / 'releases'))


def live(env):
    return os.path.basename(os.readlink(Path(env['HOME']) / 'cadence' / 'current'))


def test_refuses_without_server_env_and_never_uploads_secrets(env):
    result = deploy(env, check=False)
    assert result.returncode != 0 and 'shared/.env' in result.stderr
    assert not (Path(env['HOME']) / 'cadence' / 'current').exists()


def test_deploy_redeploy_failed_release_rollback_and_prune(env):
    base = Path(env['HOME']) / 'cadence'
    (base / 'shared').mkdir(parents=True)
    (base / 'shared' / '.env').write_text('VOICE_MODE=demo\n')

    first = deploy(env)
    assert 'is live' in first.out
    one = live(env)
    release_dir = base / 'releases' / one
    assert os.readlink(release_dir / '.env') == str(base / 'shared' / '.env')
    assert (release_dir / 'deploy' / 'compose.server.yaml').is_file()
    assert not any(p.name.startswith('.env') and p.name != '.env' and p.name != '.env.example' for p in release_dir.iterdir())
    log = Path(env['FAKE_LOG']).read_text()
    assert f'CADENCE_RELEASE={one} compose -p cadence -f compose.yaml -f deploy/compose.server.yaml build app' in log
    assert oct((base / 'shared' / '.env').stat().st_mode)[-3:] == '600'

    import time; time.sleep(1.1)
    second = deploy(env)
    two = live(env)
    assert two != one and 'Database backed up' in second.out
    assert list((base / 'shared' / 'backups').glob('cadence-*.sqlite3'))

    # An unhealthy release is not made live; the previous one is restarted without a rebuild.
    import time; time.sleep(1.1)
    bad_env = {**env, 'FAKE_HEALTH': 'unhealthy', f'FAKE_HEALTH_{two.replace("-", "_")}': 'healthy'}
    failed = deploy(bad_env, check=False)
    assert failed.returncode != 0 and 'did not become healthy' in failed.out and f'Back on {two}' in failed.out
    assert live(env) == two

    time.sleep(1.1)
    rolled = deploy(env, "--rollback", check=True)
    assert 'Rolled back' in rolled.stdout and live(env) != two

    status = deploy(env, '--status')
    assert 'Live release' in status.stdout
    assert len(releases(env)) <= 3  # KEEP=2 plus the failed release kept for inspection until the next prune


def test_checksum_mismatch_changes_nothing(env):
    base = Path(env['HOME']) / 'cadence'
    (base / 'shared').mkdir(parents=True); (base / 'shared' / '.env').write_text('VOICE_MODE=demo\n')
    (base / 'incoming').mkdir()
    bundle = base / 'incoming' / 'x.tar.gz'; bundle.write_bytes(b'tampered')
    result = subprocess.run(['bash', '-s', '--', 'deploy', 'cadence/incoming/x.tar.gz', 'r1', '0' * 64],
                            stdin=open(ROOT / 'tools' / 'deploy_remote.sh'), cwd=env['HOME'], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode != 0 and 'checksum mismatch' in result.stderr
    assert not (base / 'releases' / 'r1').exists()


def test_dirty_tree_is_refused_without_flag(env, tmp_path):
    marker = ROOT / 'tools' / '.deploy-test-untracked'
    marker.write_text('x')
    try:
        result = subprocess.run(['bash', 'tools/deploy.sh', '--host', 'fake', '--skip-checks', '--yes'], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 1 and 'uncommitted changes' in result.stderr
    finally:
        marker.unlink()


def test_public_domain_checks_caddy_block_and_network_overlay(env):
    base = Path(env['HOME']) / 'cadence'
    (base / 'shared').mkdir(parents=True)
    dotenv = base / 'shared' / '.env'
    dotenv.write_text('VOICE_MODE=live\nVOICE_OPERATOR_TOKEN=x\nCADENCE_DOMAIN=cadence.example.invalid\n')
    refused = deploy(env, check=False)
    assert refused.returncode != 0 and 'VOICE_ALLOWED_ORIGINS' in refused.stderr
    assert not (base / 'current').exists()

    dotenv.write_text('VOICE_MODE=live\nVOICE_OPERATOR_TOKEN=x\nCADENCE_DOMAIN=cadence.example.invalid\n'
                      'VOICE_ALLOWED_ORIGINS="https://cadence.example.invalid"\nCADENCE_HOST_PORT=8010\n')
    done = deploy(env)
    assert 'PUBLIC_URL=https://cadence.example.invalid' in done.stderr
    assert 'does not reach Cadence yet' in done.stdout and 'VOICE_PUBLIC_BASE_URL' in done.stderr
    caddy = deploy(env, '--caddy')
    assert 'cadence.example.invalid {' in caddy.stdout and 'reverse_proxy 127.0.0.1:8010' in caddy.stdout

    import time; time.sleep(1.1)
    with dotenv.open('a') as handle:
        handle.write('CADENCE_CADDY_NETWORK=web\n')
    missing = deploy({**env, 'FAKE_NO_NETWORK': '1'}, check=False)
    assert missing.returncode != 0 and 'does not exist' in missing.stderr
    deploy(env)
    assert '-f deploy/compose.network.yaml' in Path(env['FAKE_LOG']).read_text()
    assert 'reverse_proxy cadence:8000' in deploy(env, '--caddy').stdout
