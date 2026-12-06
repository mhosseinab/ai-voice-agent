#!/usr/bin/env python3
"""Standalone CSM audition. Preparation is offline; downloads and GPU runs are explicit."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import importlib.metadata
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/csm-audition"
PIN = json.loads((EXPERIMENT / "models.json").read_text())


def cases():
    data = json.loads((EXPERIMENT / "cases.json").read_text())
    rows = data["cases"]
    ids = set()
    for case in rows:
        if not re.fullmatch(r"[a-z_]+", case["id"]) or case["id"] in ids:
            raise ValueError("Invalid or duplicate audition case ID")
        ids.add(case["id"])
        if not all(isinstance(case.get(key), str) and 0 < len(case[key]) <= 500 for key in ("caller", "reply", "listen_for")):
            raise ValueError("Invalid audition case text")
    return rows


def summarize(rows):
    """Aggregate only successful warm runs; no interpolated or invented TTFA."""
    groups = {}
    for row in rows:
        if row.get("status") == "ok" and row.get("phase") == "warm":
            groups.setdefault(row["condition"], []).append(row)
    result = {}
    for condition, group in groups.items():
        values = sorted(row["request_to_waveform_ms"] for row in group)
        result[condition] = {
            "n": len(values), "p50_request_to_waveform_ms": values[math.ceil(len(values) * .5) - 1],
            "p95_request_to_waveform_ms": values[math.ceil(len(values) * .95) - 1],
            "mean_generation_rtf": sum(row["generation_rtf"] for row in group) / len(group),
            "first_playable_chunk_ms": None,
        }
    return result


def prepare(output: Path):
    output.mkdir(parents=True, exist_ok=False)
    template = {"voice_reference": {"audio": "/absolute/path/authorized-voice.wav", "text": "Exact words in the voice recording.", "authorized": False},
                "caller_context": {row["id"]: {"audio": f"/absolute/path/{row['id']}-caller.wav", "text": row["caller"], "authorized": False} for row in cases()}}
    (output / "context.example.json").write_text(json.dumps(template, indent=2) + "\n")
    plan = {"status": "prepared_not_run", "sample_data": True, "model": PIN, "cases": cases(),
            "conditions": ["voice_only", "with_caller_context"], "warm_repeats_per_case": 3,
            "first_playable_chunk_ms": None, "reason": "Reference waveform API is not a streaming server.",
            "gpu_rented": False, "weights_downloaded": False, "audio_generated": False}
    (output / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    print(f"Prepared {len(cases())} scripted replies in {output}. No downloads, GPU use or inference.")


def preflight():
    command = shutil.which("nvidia-smi")
    gpu = []
    if command:
        response = subprocess.run([command, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
        if response.returncode == 0:
            gpu = response.stdout.strip().splitlines()
    packages = {}
    for line in (EXPERIMENT / "requirements.in").read_text().splitlines():
        if "==" not in line:
            continue
        name, required = line.split("==")
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            installed = None
        packages[name] = {"required": required, "installed": installed, "matches": installed == required}
    ready = bool(gpu and sys.version_info[:2] == (3, 12) and all(p["matches"] for p in packages.values()))
    return {"status": "runtime_prerequisites_present" if ready else "blocked_not_run", "gpu": gpu,
            "python": sys.version.split()[0], "packages": packages, "hf_token_in_environment": bool(os.getenv("HF_TOKEN")),
            "model_access_verified": False, "cuda_inference_verified": False, "model": PIN}


def read_context(path: Path, contextual: bool):
    data = json.loads(path.read_text())
    entries = [data["voice_reference"]]
    if contextual:
        entries += [data.get("caller_context", {}).get(row["id"], {}) for row in cases()]
    for entry in entries:
        if entry.get("authorized") is not True or not isinstance(entry.get("text"), str) or not 0 < len(entry["text"]) <= 1500:
            raise ValueError("Each audio reference needs an exact transcript and authorized=true")
        audio = Path(entry.get("audio", ""))
        if not audio.is_absolute() or not audio.is_file():
            raise ValueError("Provide existing absolute reference WAV paths")
        with wave.open(str(audio), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 24000):
                raise ValueError("References must be mono PCM16 WAV at 24000 Hz")
            if not 0.5 <= wav.getnframes() / 24000 <= 20:
                raise ValueError("Reference audio must be 0.5–20 seconds")
    return data


def segment(entry, role, sf):
    audio, rate = sf.read(entry["audio"], dtype="float32")
    if rate != 24000:
        raise ValueError("Reference sample rate changed")
    return {"role": role, "content": [{"type": "text", "text": entry["text"]}, {"type": "audio", "path": audio}]}


def listening_files(output: Path, rows):
    clips = [row for row in rows if row.get("status") == "ok" and row.get("phase") == "warm" and row.get("repeat") == 0]
    random.Random(2026).shuffle(clips)
    mapping = {}
    with (output / "scorecard.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["clip", "case", "naturalness_1_5", "prosody_fit_1_5", "voice_consistency_1_5", "exact_words_yes_no", "text_errors", "notes"])
        cards = []
        for index, row in enumerate(clips, 1):
            label = f"clip-{index:02d}"
            mapping[label] = row["filename"]
            shutil.copyfile(output / row["filename"], output / f"{label}.wav")
            writer.writerow([label, row["case_id"], "", "", "", "", "", ""])
            case = next(case for case in cases() if case["id"] == row["case_id"])
            cards.append(f'<section><h2>{label}: {html.escape(row["case_id"])}</h2><p>{html.escape(case["reply"])}</p><audio controls preload="none" src="{label}.wav"></audio></section>')
    (output / "blind-key.json").write_text(json.dumps(mapping, indent=2) + "\n")
    (output / "listen.html").write_text('<!doctype html><html lang="en"><meta charset="utf-8"><title>Cadence CSM audition</title><h1>Scripted sample audio — CSM audition</h1><p>Condition names are hidden here. Rate before opening report.json or blind-key.json. Synthetic speech; fictional business; no actions executed.</p>' + "".join(cards) + '</html>')


def run(args):
    # Check references before loading a multi-gigabyte model or reserving GPU memory.
    context = read_context(args.context, args.conditions == "both")
    if args.output.exists():
        raise ValueError("Use a new output directory; existing evidence is never overwritten")
    state = preflight()
    if state["status"] != "runtime_prerequisites_present":
        raise ValueError("Run --check in the isolated locked Python 3.12 environment on an existing CUDA host")
    import numpy as np
    import soundfile as sf
    import torch
    from transformers import AutoProcessor, CsmForConditionalGeneration, set_seed

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise ValueError("A BF16-capable CUDA device is required; CPU fallback is disabled")
    args.output.mkdir(parents=True)
    report = {"status": "running", "model": PIN, "runtime": state, "rows": [], "streaming": False,
              "first_playable_chunk_ms": None, "end_to_end_voice_latency_ms": None,
              "listener_review": "not_run", "business_actions_executed": False,
              "sampling": {"do_sample": True, "temperature": .9, "top_k": 50, "max_new_tokens": 250,
                           "depth_decoder_do_sample": True, "depth_decoder_temperature": .9, "depth_decoder_top_k": 50},
              "timing_basis": "CUDA synchronized wall time; complete waveform API; preprocessing separated"}
    try:
        began = time.perf_counter()
        processor = AutoProcessor.from_pretrained(PIN["model_id"], revision=PIN["revision"], local_files_only=True, trust_remote_code=False)
        model = CsmForConditionalGeneration.from_pretrained(PIN["model_id"], revision=PIN["revision"], local_files_only=True,
                                                           dtype=torch.bfloat16, device_map="cuda:0", trust_remote_code=False).eval()
        torch.cuda.synchronize()
        report["model_load_ms"] = (time.perf_counter() - began) * 1000
        report["gpu_name"] = torch.cuda.get_device_name(0)
        voice = segment(context["voice_reference"], "1", sf)
        conditions = ["voice_only", "with_caller_context"] if args.conditions == "both" else ["voice_only"]
        jobs = [("cold", cases()[0], "voice_only", 0)]
        jobs += [("warm", case, condition, repeat) for repeat in range(args.repeats) for case in cases() for condition in conditions]
        for index, (phase, case, condition, repeat) in enumerate(jobs):
            row = {"phase": phase, "case_id": case["id"], "condition": condition, "repeat": repeat,
                   "seed": 1200 + repeat, "status": "running", "first_playable_chunk_ms": None}
            report["rows"].append(row)
            try:
                conversation = [voice]
                if condition == "with_caller_context":
                    conversation.append(segment(context["caller_context"][case["id"]], "0", sf))
                conversation.append({"role": "1", "content": [{"type": "text", "text": case["reply"]}]})
                set_seed(row["seed"])
                torch.cuda.synchronize()
                began = time.perf_counter()
                inputs = processor.apply_chat_template(conversation, tokenize=True, return_dict=True).to(model.device)
                if "input_values" in inputs:
                    inputs["input_values"] = inputs["input_values"].to(dtype=model.codec_model.dtype)
                torch.cuda.synchronize()
                prep_ms = (time.perf_counter() - began) * 1000
                torch.cuda.reset_peak_memory_stats()
                began = time.perf_counter()
                with torch.inference_mode():
                    audio = model.generate(**inputs, output_audio=True, do_sample=True, temperature=.9, top_k=50,
                                           depth_decoder_do_sample=True, depth_decoder_temperature=.9,
                                           depth_decoder_top_k=50, max_new_tokens=250)
                # Include transfer to host: the waveform isn't playable by a client until then.
                waveform = audio[0].detach().float().cpu().numpy()
                torch.cuda.synchronize()
                elapsed = (time.perf_counter() - began) * 1000
                if waveform.ndim != 1 or waveform.size == 0 or not np.isfinite(waveform).all() or np.max(np.abs(waveform)) < 1e-5:
                    raise ValueError("Invalid or silent generated waveform")
                filename = f"{index:03d}-{case['id']}-{condition}-{repeat}.wav"
                sf.write(args.output / filename, waveform, 24000, subtype="PCM_16")
                seconds = len(waveform) / 24000
                row.update(status="ok", filename=filename, preprocessing_ms=prep_ms, generation_ms=elapsed,
                           request_to_waveform_ms=prep_ms + elapsed, audio_seconds=seconds,
                           generation_rtf=elapsed / 1000 / seconds, possibly_truncated=seconds >= 19.8,
                           peak_amplitude=float(np.max(np.abs(waveform))),
                           rms_amplitude=float(np.sqrt(np.mean(waveform ** 2))),
                           torch_peak_allocated_bytes=torch.cuda.max_memory_allocated(),
                           torch_peak_reserved_bytes=torch.cuda.max_memory_reserved(),
                           waveform_sha256=hashlib.sha256((args.output / filename).read_bytes()).hexdigest())
            except Exception as exc:
                row.update(status="failed", error_type=type(exc).__name__)
                raise
        report["status"] = "generated_pending_listening"
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__)
    finally:
        report["summary"] = summarize(report["rows"])
        (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        listening_files(args.output, report["rows"])
    print(f"{report['status']}: {args.output / 'report.json'}")
    return 0 if report["status"] == "generated_pending_listening" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    for flag in ("prepare", "check", "download", "run"):
        modes.add_argument("--" + flag, action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/csm-audition")
    parser.add_argument("--context", type=Path)
    parser.add_argument("--conditions", choices=["voice_only", "both"], default="both")
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    try:
        if args.prepare:
            prepare(args.output)
            return 0
        if args.check:
            state = preflight()
            print(json.dumps(state, indent=2))
            return 0 if state["status"] == "runtime_prerequisites_present" else 1
        if args.download:
            from huggingface_hub import snapshot_download
            snapshot_download(PIN["model_id"], revision=PIN["revision"],
                              allow_patterns=["*.json", "*.jinja", "*.safetensors", "prompts/*.wav"])
            print("Pinned checkpoint cached. Access and license approval are managed by your Hugging Face account.")
            return 0
        if not args.context:
            raise ValueError("--run requires --context /absolute/path/context.json")
        return run(args)
    except Exception as exc:
        # Hub exceptions can include URLs or credential details; do not print provider bodies.
        message = str(exc) if type(exc) in (ValueError, FileExistsError) else "See the access/setup instructions; provider details omitted."
        print(f"BLOCKED ({type(exc).__name__}): {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
