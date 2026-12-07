"""deploy/deploy-vps.sh against LABELED FAKES of docker and curl.

Proves the release bookkeeping, backups, fallback and refusals. It does not prove a real
image pull, Docker health checks, Caddy or the GitHub workflow.
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'deploy' / 'deploy-vps.sh'
GOOD = 'ghcr.io/mhosseinab/ai-voice-agent@sha256:' + 'a' * 64
NEWER = 'ghcr.io/mhosseinab/ai-voice-agent@sha256:' + 'b' * 64
BAD = 'ghcr.io/mhosseinab/ai-voice-agent@sha256:' + 'c' * 64

FAKE_DOCKER = """#!/usr/bin/env bash
# fake docker: logs calls; an image containing FAKE_BAD never becomes healthy
echo "IMAGE=${CADENCE_IMAGE:-} $*" >> "$FAKE_LOG"
args="$*"
if [[ $args == *" up "* && -n ${FAKE_BAD:-} && ${CADENCE_IMAGE:-} == *"$FAKE_BAD"* ]]; then exit 1; fi
if [[ $args == *" up "* ]]; then echo "$CADENCE_IMAGE" > "$FAKE_RUNNING"; fi
if [[ $args == *" cp app:"* ]]; then touch "${@: -1}"; fi
if [[ $args == *" logs "* ]]; then echo "fake log line"; fi
exit 0
"""
FAKE_CURL = """#!/usr/bin/env bash
# fake curl: the running fake container answers readiness
[[ -s $FAKE_RUNNING ]] && echo '{"mode":"live","ready":true}' && exit 0
exit 22
"""


@pytest.fixture
def env(tmp_path):
    bin_dir, root = tmp_path / 'bin', tmp_path / 'opt-cadence'
    bin_dir.mkdir(); root.mkdir()
    for name, body in (('docker', FAKE_DOCKER), ('curl', FAKE_CURL)):
        (bin_dir / name).write_text(body); (bin_dir / name).chmod(0o755)
    (root / '.env').write_text('VOICE_MODE=live\nVOICE_OPERATOR_TOKEN=long-token\n'
                               'VOICE_ALLOWED_ORIGINS="https://cadence.blublux.com"\nCADENCE_HOST_PORT=8010\n')
    return {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'FAKE_LOG': str(tmp_path / 'docker.log'),
            'FAKE_RUNNING': str(tmp_path / 'running')}, root


def run(env, *args):
    return subprocess.run(['bash', str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)


def test_deploy_records_images_backs_up_and_rolls_back(env):
    env, root = env
    first = run(env, 'deploy', GOOD, str(root))
    assert first.returncode == 0, first.stderr
    assert (root / 'deployed-image').read_text().strip() == GOOD
    assert os.readlink(root / 'current') == str(SCRIPT.parent)
    log = Path(env['FAKE_LOG']).read_text()
    assert f'IMAGE={GOOD} compose --project-name cadence-production --env-file {root}/.env' in log
    assert ' pull app' in log and 'up --detach --wait --wait-timeout 180 app' in log

    second = run(env, 'deploy', NEWER, str(root))
    assert second.returncode == 0 and 'Database backed up' in second.stdout
    assert (root / 'previous-image').read_text().strip() == GOOD
    assert oct((root / 'backups').stat().st_mode)[-3:] == '700'
    assert len(list((root / 'backups').glob('cadence-*.sqlite3'))) == 1

    failed = run({**env, 'FAKE_BAD': 'c' * 64}, 'deploy', BAD, str(root))
    assert failed.returncode == 1 and 'did not become healthy' in failed.stderr and 'Back on the previous image' in failed.stderr
    assert (root / 'deployed-image').read_text().strip() == NEWER
    assert Path(env['FAKE_RUNNING']).read_text().strip() == NEWER

    rolled = run(env, 'rollback', str(root))
    assert rolled.returncode == 0 and f'Rolled back to {GOOD}' in rolled.stdout
    assert (root / 'deployed-image').read_text().strip() == GOOD
    assert (root / 'previous-image').read_text().strip() == NEWER

    status = run(env, 'status', str(root))
    assert f'Live image:     {GOOD}' in status.stdout and 'answering on 127.0.0.1:8010' in status.stdout
    assert 'fake log line' in run(env, 'logs', str(root), '20').stdout


@pytest.mark.parametrize('args, message', [
    (('deploy', 'ghcr.io/x/y:latest', '/opt/cadence'), 'immutable GHCR sha256'),
    (('deploy', GOOD, 'relative/path'), 'absolute deployment path'),
    (('deploy', GOOD, '/'), 'absolute deployment path'),
    (('deploy', GOOD, "/opt/cadence;rm -rf ~"), 'absolute deployment path'),
])
def test_refuses_unsafe_arguments(env, args, message):
    env, _ = env
    result = run(env, *args)
    assert result.returncode == 2 and message in result.stderr


def test_refuses_missing_or_unsafe_configuration(env):
    env, root = env
    (root / '.env').write_text('VOICE_ALLOWED_ORIGINS=https://cadence.blublux.com\n')
    assert 'VOICE_OPERATOR_TOKEN' in run(env, 'deploy', GOOD, str(root)).stderr
    (root / '.env').write_text('VOICE_OPERATOR_TOKEN=t\n')
    assert 'VOICE_ALLOWED_ORIGINS' in run(env, 'deploy', GOOD, str(root)).stderr
    (root / '.env').unlink()
    assert 'Missing private VPS file' in run(env, 'deploy', GOOD, str(root)).stderr
    assert not (root / 'deployed-image').exists()


def test_status_and_rollback_before_first_deploy(env):
    env, root = env
    assert 'Nothing is deployed yet' in run(env, 'status', str(root)).stdout
    assert 'No previous image' in run(env, 'rollback', str(root)).stderr
