"""Offline preparation/evidence checks; no model or CUDA inference is simulated."""
import importlib.util
import json
from pathlib import Path
import wave

import pytest

path = Path(__file__).resolve().parents[1] / "tools/csm_audition.py"
spec = importlib.util.spec_from_file_location("csm_audition", path)
audition = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audition)


def test_preparation_never_claims_generated_audio_and_preserves_existing_outputs(tmp_path):
    output = tmp_path / "audition"
    audition.prepare(output)
    plan = json.loads((output / "plan.json").read_text())
    assert plan["status"] == "prepared_not_run"
    assert not plan["weights_downloaded"] and not plan["audio_generated"] and not plan["gpu_rented"]
    assert plan["first_playable_chunk_ms"] is None
    assert len(plan["cases"]) == 6
    assert len(plan["model"]["revision"]) == 40
    assert not list(output.glob("*.wav"))
    with pytest.raises(FileExistsError):
        audition.prepare(output)


def test_summary_excludes_cold_and_failed_runs_and_keeps_ttfa_null():
    rows = [{"phase": "warm", "status": "ok", "condition": "voice_only", "request_to_waveform_ms": x, "generation_rtf": .5} for x in (100, 200, 300)]
    rows += [{"phase": "cold", "status": "ok", "condition": "voice_only", "request_to_waveform_ms": 9999},
             {"phase": "warm", "status": "failed", "condition": "voice_only"}]
    result = audition.summarize(rows)["voice_only"]
    assert result["n"] == 3 and result["p50_request_to_waveform_ms"] == 200
    assert result["p95_request_to_waveform_ms"] == 300
    assert result["first_playable_chunk_ms"] is None


def test_reference_requires_permission_and_supported_audio_before_model_loading(tmp_path):
    audio = tmp_path / "reference.wav"
    with wave.open(str(audio), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(bytes(32000))
    data = {"voice_reference": {"audio": str(audio), "text": "An authorized voice reference.", "authorized": False}}
    manifest = tmp_path / "context.json"
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="authorized"):
        audition.read_context(manifest, False)
    data["voice_reference"]["authorized"] = True
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="24000"):
        audition.read_context(manifest, False)
    with wave.open(str(audio), "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        out.writeframes(bytes(48000))
    assert audition.read_context(manifest, False)["voice_reference"]["authorized"]
    with pytest.raises(ValueError, match="authorized"):
        audition.read_context(manifest, True)


def test_listening_page_uses_blind_names_and_empty_human_ratings(tmp_path):
    original = tmp_path / "voice_only.wav"
    original.write_bytes(b"labeled placeholder; not generated audio")
    audition.listening_files(tmp_path, [{"status": "ok", "phase": "warm", "repeat": 0, "case_id": "hours", "filename": original.name}])
    page = (tmp_path / "listen.html").read_text()
    assert 'src="clip-01.wav"' in page and 'src="voice_only.wav"' not in page
    assert (tmp_path / "clip-01.wav").read_bytes() == original.read_bytes()
    assert (tmp_path / "scorecard.csv").read_text().splitlines()[1].endswith(",,,,,,")
