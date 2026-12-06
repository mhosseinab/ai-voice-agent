"""Bounded local acoustic observations; never controls the live turn gate."""
from __future__ import annotations

import asyncio
import contextlib
import math
import time
from collections.abc import Callable
from typing import Protocol


class AudioAnalyzer(Protocol):
    async def analyze(self, pcm: bytes) -> dict: ...
    async def close(self) -> None: ...


class LocalTurnAnalyzer:
    def __init__(self):
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

        self.analyzer = LocalSmartTurnAnalyzerV3(cpu_count=1, sample_rate=16000)
        self.analyzer.set_sample_rate(16000)
        # Never allow the SDK's optional diagnostic WAV logger for caller audio.
        self.analyzer._log_data = False

    async def analyze(self, pcm: bytes) -> dict:
        self.analyzer.clear()
        self.analyzer.append_audio(pcm, is_speech=True)
        _, metrics = await self.analyzer.analyze_end_of_turn()
        if metrics is None:
            raise ValueError("No acoustic evidence")
        return {"is_complete": metrics.is_complete, "probability": metrics.probability,
                "inference_ms": metrics.e2e_processing_time_ms}

    async def close(self) -> None:
        self.analyzer.clear()
        await self.analyzer.cleanup()


class AudioTurnObserver:
    def __init__(self, session, analyzer: AudioAnalyzer | None = None):
        self.session = session
        self.analyzer = analyzer
        self.task: asyncio.Task | None = None
        self.closed = False

    async def start(self) -> None:
        try:
            if self.analyzer is None:
                self.analyzer = await asyncio.to_thread(LocalTurnAnalyzer)
        except Exception:
            self.session.emit("turn.audio.observation", {"observation_only": True,
                "model": "smart-turn-v3.2-cpu", "status": "unavailable", "reason": "model_load_failed",
                "probability": None, "is_complete": None, "current": False})

    def observe(self, pcm: bytes, source: dict, *, current: Callable[[], bool] | None = None) -> None:
        if self.closed or self.analyzer is None or not pcm:
            return
        if self.task and not self.task.done():
            return  # No queued snapshots or concurrent access to the analyzer.
        self.task = self.session.spawn(self._observe(bytes(pcm[-8 * 32000:]), dict(source), current, time.monotonic()))

    async def _observe(self, pcm: bytes, source: dict, current: Callable[[], bool] | None, started: float) -> None:
        result = {**source, "model": "smart-turn-v3.2-cpu", "observation_only": True,
                  "input_kind": "audio", "audio_ms": len(pcm) / 32,
                  "status": "unavailable", "probability": None, "is_complete": None,
                  "inference_ms": None}
        try:
            prediction = await self.analyzer.analyze(pcm)
            probability, inference_ms = prediction["probability"], prediction["inference_ms"]
            if (type(prediction["is_complete"]) is not bool or type(probability) not in (int, float)
                    or not math.isfinite(probability) or not 0 <= probability <= 1
                    or type(inference_ms) not in (int, float) or not math.isfinite(inference_ms) or inference_ms < 0):
                raise ValueError("Invalid acoustic prediction")
            result.update(status="available", is_complete=prediction["is_complete"],
                          probability=probability, inference_ms=inference_ms)
        except asyncio.CancelledError:
            raise
        except Exception:
            result["reason"] = "inference_failed"
        result["round_trip_ms"] = (time.monotonic() - started) * 1000
        result["current"] = (not self.closed and not self.session.ended and not self.session.paused
                             and not self.session.muted and source["source_generation"] == self.session.generation
                             and (current is None or current()))
        if not self.closed and not self.session.ended:
            self.session.emit("turn.audio.observation", result)

    async def close(self) -> None:
        self.closed = True
        if self.task and not self.task.done():
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        if self.analyzer is not None:
            await self.analyzer.close()
