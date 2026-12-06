"""Offline preparation checks; these do not prove a Vast VM or CUDA runtime."""
import importlib.util
from pathlib import Path
import stat
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_vast_env_generates_private_independent_secrets_without_copying_provider_key(tmp_path, monkeypatch):
    template = tmp_path / "deploy/vast-ai/.env.example"
    template.parent.mkdir(parents=True)
    template.write_text((ROOT / "deploy/vast-ai/.env.example").read_text())
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-copied")
    destination = load_tool("vast_env").create_environment(tmp_path)
    values = dict(line.split("=", 1) for line in destination.read_text().splitlines() if line and not line.startswith("#"))
    secrets = [values[key] for key in ("VOICE_OPERATOR_TOKEN", "VOICE_SESSION_SECRET", "VOICE_SPEECH_WORKER_TOKEN")]
    assert len(set(secrets)) == 3 and all(len(value) >= 48 for value in secrets)
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert values["GEMINI_API_KEY"] == ""
    assert values["VOICE_TELEPHONY_ENABLED"] == "false"
    assert values["VOICE_DECISION_ADAPTATION"] == "false"
    original = destination.read_text()
    with pytest.raises(FileExistsError):
        load_tool("vast_env").create_environment(tmp_path)
    assert destination.read_text() == original
    assert destination.read_text().count("must-not-be-copied") == 0


def test_bundle_excludes_credentials_runtime_audio_dependencies_and_symlinks(tmp_path):
    source = tmp_path / "source"
    files = {
        "apps/agent/voice_agent/main.py": "safe source",
        "apps/agent/.env": "credential-marker",
        "apps/dashboard/node_modules/package/index.js": "dependency-marker",
        "tests/audio/caller.wav": "audio-marker",
        "apps/speech/runtime/callback.sqlite3-wal": "customer-marker",
        "deploy/vast-ai/.env.example": "GEMINI_API_KEY=\n",
        "deploy/vast-ai/.env.production": "credential-marker",
        "deploy/private.pem": "private-key-marker",
        "data/business.json": '{"sample":true}',
        "data/customer.json": "customer-marker",
        "runtime/callback.sqlite3": "customer-marker",
    }
    for name, value in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    (source / "apps/agent/leak.py").symlink_to(source / "apps/agent/.env")
    destination = tmp_path / "bundle.tar.gz"
    tool = load_tool("vast_bundle")
    assert len(tool.create_bundle(source, destination)) == 64
    with tarfile.open(destination) as archive:
        assert set(archive.getnames()) == {"apps/agent/voice_agent/main.py", "deploy/vast-ai/.env.example", "data/business.json"}
    with pytest.raises(FileExistsError):
        tool.create_bundle(source, destination)
