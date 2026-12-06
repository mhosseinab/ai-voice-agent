"""Pipecat audio/VAD bridge; PydanticAI remains the only business-tool owner."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    Frame, InputAudioRawFrame, OutputAudioRawFrame,
    VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.workers.runner import WorkerRunner

from .protocol import AudioPacket, pack_audio, unpack_audio
from .audio_turn_observer import AudioTurnObserver
from .turn_taking import TurnContext, decision_text_key


def unfinished_transcript(text: str) -> bool:
    """Conservative pilot cue, not Sesame's learned turn-taking model."""
    words = " ".join(re.findall(r"[a-z']+", text.lower().replace("’", "'")))
    return bool(re.search(r"\b(?:and|because|but|or|my name is|my email is|my number is|i would like|i'd like|i need to|let me|i'm interested in|i am interested in|could you tell me|can you tell me)\s*$", words))


@dataclass
class CaptureTurn:
    generation: int
    context: TurnContext
    overlap: bool = False
    confirmed: bool = False
    speech_seconds: float = 0.0
    stopped_at: float | None = None
    revision: int = 0
    latest_text: str = ""
    decision_task: asyncio.Task | None = None
    decision_calls: int = 0
    requested_revision: int = -1
    voice_revision: int = 0
    quiet_seconds: float = 0.0
    endpoint_preview: asyncio.Task | None = None
    endpoint_preview_key: tuple | None = None
    endpoint_preview_calls: int = 0
    overlap_key: tuple | None = None
    quiet_epoch: int = 0
    preview_quiet_epoch: int = -1


class BrowserFrameSerializer(FrameSerializer):
    """Versioned binary protocol shared with the browser AudioWorklets."""

    async def deserialize(self, data: str | bytes):
        if not isinstance(data, bytes):
            raise ValueError("Audio WebSocket accepts binary PCM packets only")
        packet = unpack_audio(data)
        if packet.kind != 1 or packet.sample_rate != 16000 or packet.phrase != 0:
            raise ValueError("Caller packets must be mono 16 kHz PCM with phrase zero")
        if len(packet.pcm) != 640:
            raise ValueError("Caller packets must contain 320 samples (20 ms)")
        frame = InputAudioRawFrame(packet.pcm, 16000, 1)
        frame.metadata["packet"] = packet
        return frame

    async def serialize(self, frame: Frame):
        if not isinstance(frame, OutputAudioRawFrame):
            return None
        packet = frame.metadata.get("packet")
        if not isinstance(packet, AudioPacket):
            raise ValueError("Output frame is missing generation metadata")
        return pack_audio(packet)


class UtteranceBridge(FrameProcessor):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.preroll = deque(maxlen=20)  # 400 ms preserves speech before sustained VAD start.
        self.utterance = bytearray()
        self.speaking = False
        self.overlong = False
        self.live_queue = None
        self.live_task = None
        self.recognition = None
        self.endpoint_task = None
        self.capture_turn = None
        self.audio_observer = None
        self.context_enabled = self.streaming and getattr(session.settings, "context_aware_turn_taking", False) and getattr(session, "transport", "browser") == "browser"

    @property
    def streaming(self):
        return getattr(self.session.settings, "speech_provider", "worker") == "qwen"

    async def close_capture(self):
        self.cancel_capture()
        if self.live_task and not self.live_task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await self.live_task
        self.live_task = None

    def cancel_capture(self):
        capture = self.capture_turn
        if capture and capture.decision_task and capture.decision_task is not asyncio.current_task():
            capture.decision_task.cancel()
        if capture:
            self.discard_endpoint_preview(capture)
        self.capture_turn = None
        self.live_queue = None
        if self.endpoint_task and self.endpoint_task is not asyncio.current_task():
            self.endpoint_task.cancel()
        self.endpoint_task = None
        if self.live_task and self.live_task is not asyncio.current_task() and not self.live_task.done():
            self.live_task.cancel()

    def stream_packet(self, pcm):
        if self.live_queue is None:
            return
        try:
            self.live_queue.put_nowait(pcm)
        except asyncio.QueueFull:
            self.overlong = True
            self.live_queue = None
            if self.live_task:
                self.live_task.cancel()
            self.session.emit("error", {"code": "asr_backpressure", "message": "Speech connection is too slow. Please try again.", "recoverable": True})

    async def recognize_stream(self, queue, capture):
        stream = None
        try:
            stream = await self.session.manager.speech.start_stream(f"{self.session.id}-{capture.generation}-asr")
            self.recognition = stream
            while True:
                pcm = await queue.get()
                if pcm is None:
                    break
                await stream.send(pcm)
            started = time.monotonic()
            result = await stream.finish()
            if self.capture_turn is not capture or capture.generation != self.session.generation or self.session.ended or self.session.paused or self.session.muted:
                return
            if capture.overlap and not capture.confirmed:
                decision = await self.final_overlap_decision(capture, result["text"])
                if not self.capture_current(capture):
                    return
                intent = (decision.get("overlap_intent") or {})
                backchannel = (decision.get("status") == "available" and intent.get("choice") == "backchannel"
                               and intent.get("probabilities", {}).get("backchannel", 0) >= .8
                               and not capture.context.awaiting_answer and not capture.context.callback_pending)
                if backchannel:
                    self.session.emit("speech.backchannel", {"text": result["text"], "speech_ms": capture.speech_seconds * 1000,
                                      "reason": "native_decision_backchannel"})
                    return
                if not result["text"].strip():
                    self.session.emit("turn.candidate.discarded", {"reason": "no_recognized_speech"})
                    return
                await self.confirm_interruption(capture, "final_transcript")
            if capture.overlap:
                self.set_answer_clock(capture)
            await self.session.receive_transcript(result["text"], capture.generation, (time.monotonic() - started) * 1000)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self.capture_turn is capture and capture.generation == self.session.generation and not self.session.ended and not self.session.paused:
                if capture.overlap and not capture.confirmed:
                    await self.confirm_interruption(capture, "recognition_unavailable")
                self.session.emit("error", {"code": "asr_failed", "message": f"Speech recognition failed ({type(exc).__name__}). Please try again.", "recoverable": True})
        finally:
            if stream is not None:
                await stream.close()
                if self.recognition is stream:
                    self.recognition = None

    def overlap_context(self):
        phrases = [p for p in getattr(self.session, "phrases", {}).values()
                   if p.generation == self.session.generation and p.played > 0
                   and p.status not in {"heard", "interrupted"}]
        speaking = getattr(self.session, "state", None) in {"speaking", "thinking"} and bool(phrases)
        if not phrases:
            heard = [p for p in getattr(self.session, "phrases", {}).values()
                     if p.status == "heard" and getattr(p, "kind", "answer") == "answer"]
            phrases = [max(heard, key=lambda p: (p.generation, p.phrase_id))] if heard else []
        pending = getattr(self.session, "pending_callback", None)
        return TurnContext(speaking, any("?" in p.text for p in phrases if getattr(p, "kind", "answer") != "filler"),
                           bool(pending), " ".join(p.text for p in phrases)[-1000:],
                           bool(pending and pending.get("readback_complete")))

    async def confirm_interruption(self, capture, reason):
        if self.capture_turn is not capture or capture.confirmed or capture.generation != self.session.generation:
            return
        capture.confirmed = True
        await self.session.user_speech_started(preserve_capture=True)
        capture.generation = self.session.generation
        self.session.emit("turn.interruption", {"reason": reason, "speech_ms": capture.speech_seconds * 1000})

    def capture_current(self, capture):
        return (self.capture_turn is capture and capture.generation == self.session.generation
                and not self.session.ended and not self.session.paused and not self.session.muted)

    async def turn_decision(self, capture, text, phase, *, final=False, revision=None, speculative=False):
        revision = capture.revision if revision is None else revision
        generation = capture.generation
        context = {"agent_speaking": capture.context.agent_speaking,
                   "awaiting_answer": capture.context.awaiting_answer,
                   "callback_pending": capture.context.callback_pending,
                   "readback_complete": capture.context.readback_complete,
                   "assistant_statement": capture.context.assistant_text if not capture.context.awaiting_answer else "",
                   "assistant_question": capture.context.assistant_text if capture.context.awaiting_answer else "",
                   "speech_duration_ms": capture.speech_seconds * 1000, "transcript_final": final}
        started = time.monotonic()
        source = {"phase": phase, "source_generation": generation, "revision": revision, "speculative": speculative}
        self.session.emit("turn.decision.requested", source)
        try:
            async with asyncio.timeout(self.session.settings.turn_decision_deadline_seconds + .1):
                result = await self.session.manager.decisions.decide_turn_taking(
                    text, context, phase=phase, generation=generation, revision=revision)
        except asyncio.CancelledError:
            self.session.emit("turn.decision.cancelled", {**source, "elapsed_ms": (time.monotonic() - started) * 1000})
            raise
        except Exception:
            result = {"status": "unavailable", "reason": "turn_decision_unavailable"}
        if hasattr(self.session, "metrics"):
            tokens = result.get("input_tokens", 0)
            if type(tokens) is int and tokens >= 0:
                self.session.metrics["decision_input_tokens"] += tokens
        current = (self.capture_current(capture) and revision == capture.revision
                   and result.get("source_generation") == generation and result.get("revision") == revision
                   and result.get("phase") == phase
                   and (final or decision_text_key(text, phase) == decision_text_key(getattr(self.recognition, "latest_text", text), phase)))
        self.session.emit("turn.decision", {**result, "current": current, "speculative": speculative, "evidence_text": text[:300],
                          "round_trip_ms": (time.monotonic() - started) * 1000})
        return result if current else {"status": "unavailable", "reason": "stale_turn_decision"}

    async def decide_overlap(self, capture, text, revision):
        result = await self.turn_decision(capture, text, "overlap", revision=revision)
        if not self.capture_current(capture) or capture.confirmed or capture.revision != revision:
            return result
        intent = (result.get("overlap_intent") or {})
        if (result.get("status") == "available" and intent.get("choice") == "interruption"
                and intent.get("probabilities", {}).get("interruption", 0) >= .7):
            await self.confirm_interruption(capture, "native_decision_interruption")
        return result

    async def consider_interruption(self, capture):
        if not capture or not capture.overlap or capture.confirmed:
            return
        if capture.speech_seconds >= self.session.settings.interruption_decision_seconds:
            await self.confirm_interruption(capture, "sustained_speech_fallback")
            return
        text = getattr(self.recognition, "latest_text", "").strip()
        if decision_text_key(text, "overlap") != decision_text_key(capture.latest_text, "overlap"):
            capture.revision += 1
        capture.latest_text = text
        if (not text or capture.decision_calls >= 3 or capture.requested_revision == capture.revision
                or capture.decision_task and not capture.decision_task.done()):
            return
        # At most three provisional decisions plus one final decision per overlap.
        # Revisions gate slow responses; each new request uses the newest evidence.
        capture.decision_calls += 1
        capture.requested_revision = capture.revision
        capture.overlap_key = self.preview_key(capture, text, "overlap")
        capture.decision_task = self.session.spawn(self.decide_overlap(capture, text, capture.revision))

    def preview_key(self, capture, text, phase):
        return (capture.generation, capture.voice_revision, capture.context, decision_text_key(text, phase))

    def discard_endpoint_preview(self, capture):
        if capture.endpoint_preview and not capture.endpoint_preview.done():
            capture.endpoint_preview.cancel()
        capture.endpoint_preview = None
        capture.endpoint_preview_key = None

    def prepare_endpoint(self, capture, voiced, duration):
        if not self.context_enabled or capture.overlap:
            return
        if voiced:
            if capture.quiet_seconds:
                capture.quiet_epoch += 1
            capture.quiet_seconds = 0
            # Invalidate the judgment, but let bounded read-only work finish so
            # the provider connection stays reusable. Stop/reset still cancel it.
            capture.endpoint_preview_key = None
            return
        capture.quiet_seconds += duration
        text = getattr(self.recognition, "latest_text", "").strip()
        if (capture.quiet_seconds < .16 or not text or capture.endpoint_preview_calls >= 2
                or capture.preview_quiet_epoch == capture.quiet_epoch):
            return
        key = self.preview_key(capture, text, "endpoint")
        if capture.endpoint_preview_key == key or capture.endpoint_preview and not capture.endpoint_preview.done():
            return
        capture.revision += 1
        capture.endpoint_preview_calls += 1
        capture.preview_quiet_epoch = capture.quiet_epoch
        capture.endpoint_preview_key = key
        capture.endpoint_preview = self.session.spawn(self.turn_decision(capture, text, "endpoint", speculative=True))

    def record_reuse(self, capture, result, phase, final=False):
        self.session.emit("turn.decision.reused", {"phase": phase, "source_generation": result.get("source_generation"),
                          "source_revision": result.get("revision"), "revision": capture.revision,
                          "after_final_asr": final, "reason": "same_capture_text_context_and_voiced_audio"})

    async def final_overlap_decision(self, capture, text):
        current = self.overlap_context()
        if ((current.callback_pending and not capture.context.callback_pending)
                or (current.awaiting_answer and not capture.context.awaiting_answer)):
            # A new question/readback must not inherit an acknowledgment judgment
            # made before that context existed. Never discard its potential answer.
            capture.context = TurnContext(capture.context.agent_speaking,
                current.awaiting_answer or capture.context.awaiting_answer,
                current.callback_pending or capture.context.callback_pending,
                current.assistant_text, current.readback_complete)
            capture.revision += 1
        task = capture.decision_task
        if task and capture.overlap_key == self.preview_key(capture, text, "overlap") and not task.cancelled():
            result = await asyncio.shield(task)
            intent = (result or {}).get("overlap_intent") or {}
            if capture.confirmed:
                return result
            if (self.capture_current(capture) and result and result.get("status") == "available"
                    and intent.get("choice") == "backchannel" and intent.get("probabilities", {}).get("backchannel", 0) >= .8):
                self.record_reuse(capture, result, "overlap", final=True)
                return result
        if task and not task.done():
            task.cancel()
        capture.revision += 1
        return await self.turn_decision(capture, text, "overlap", final=True)

    async def endpoint_decision(self, capture, text):
        task = capture.endpoint_preview
        key = self.preview_key(capture, text, "endpoint")
        if task and capture.endpoint_preview_key == key and not task.cancelled():
            result = await asyncio.shield(task)
            latest = getattr(self.recognition, "latest_text", "").strip()
            if (self.capture_current(capture) and key == self.preview_key(capture, latest, "endpoint")
                    and result.get("status") == "available"):
                self.record_reuse(capture, result, "endpoint")
                return result
        elif task and not task.done():
            # Finish bounded work before the fresh request so it can reuse the
            # same connection instead of opening a competing cold connection.
            await asyncio.shield(task)
            if not self.capture_current(capture) or self.speaking:
                return {"status": "unavailable", "reason": "stale_turn_decision"}
        text = getattr(self.recognition, "latest_text", "").strip()
        capture.endpoint_preview_key = None
        capture.revision += 1
        return await self.turn_decision(capture, text, "endpoint")

    async def decide_endpoint(self, capture, pcm):
        started = time.monotonic()
        # Give an already-running recognizer a short opportunity to publish text.
        for _ in range(5):
            if getattr(self.recognition, "latest_text", "").strip():
                break
            await asyncio.sleep(.05)
        for _ in range(2):
            text = getattr(self.recognition, "latest_text", "").strip()
            result = await self.endpoint_decision(capture, text)
            if not self.capture_current(capture) or self.speaking:
                return
            if result.get("reason") != "stale_turn_decision":
                break
        if not self.capture_current(capture) or self.speaking:
            return
        probability = (result.get("turn_complete") or {}).get("probability_yes")
        complete = result.get("status") == "available" and probability is not None and probability >= .9
        # No lexical endpoint classifier: unavailable/uncertain decisions wait a
        # bounded grace, then finalize ASR rather than deadlocking the caller.
        # Keep an explicit pause window independent of when the speculative
        # request finishes. Faster inference must not truncate an unfinished turn.
        pause_deadline = capture.stopped_at + 2 * self.session.settings.unfinished_turn_wait_seconds
        wait = 0 if complete else max(0, pause_deadline - time.monotonic())
        self.session.emit("turn.endpoint", {"complete": complete, "probability": probability,
                          "processing_ms": (time.monotonic() - started) * 1000, "extra_wait_ms": wait * 1000,
                          "source": "decision-model", "status": result.get("status")})
        if wait:
            self.session.emit("speech.endpoint_wait", {"reason": "native_incomplete_or_unavailable", "extra_wait_ms": wait * 1000})
            await asyncio.sleep(wait)
        if not self.capture_current(capture) or self.speaking:
            return
        self.endpoint_task = None
        await self.finish_utterance()

    async def finish_after_pause(self, delay):
        await asyncio.sleep(delay)
        self.endpoint_task = None
        await self.finish_utterance()

    def set_answer_clock(self, capture):
        if capture and capture.stopped_at and hasattr(self.session, "metrics"):
            self.session.metrics["endpoint_wait_ms"] = (time.monotonic() - capture.stopped_at) * 1000
        self.session.last_end = capture.stopped_at if capture and capture.stopped_at else time.monotonic()

    async def finish_utterance(self):
        pcm = bytes(self.utterance)
        valid = not self.overlong
        self.speaking = False
        self.overlong = False
        self.utterance.clear()
        self.preroll.clear()
        if valid and pcm:
            if self.streaming:
                capture = self.capture_turn
                if not capture or not capture.overlap or capture.confirmed:
                    self.set_answer_clock(capture)
                self.session.emit("speech.ended", {"duration_ms": len(pcm) / 32})
                self.stream_packet(None)
                self.live_queue = None
            else:
                await self.session.receive_utterance(pcm)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if direction != FrameDirection.DOWNSTREAM:
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, InputAudioRawFrame):
            if self.session.capture_enabled and not self.session.muted and not self.session.paused:
                self.preroll.append(frame.audio)
                if (self.speaking or self.endpoint_task is not None) and not self.overlong:
                    if self.streaming:
                        self.stream_packet(frame.audio)
                    self.utterance.extend(frame.audio)
                    if self.capture_turn and self.speaking:
                        # Count voiced PCM, excluding trailing VAD silence, for the
                        # short-backchannel limit and sustained-speech safety valve.
                        samples = np.frombuffer(frame.audio, dtype="<i2").astype(np.float32)
                        voiced = samples.size > 0 and float(np.mean(samples * samples)) > (32768 * .008) ** 2
                        if voiced:
                            self.capture_turn.speech_seconds += len(frame.audio) / 32000
                            self.capture_turn.voice_revision += 1
                        self.prepare_endpoint(self.capture_turn, voiced, len(frame.audio) / 32000)
                        await self.consider_interruption(self.capture_turn)
                    if len(self.utterance) >= 32000 * self.session.settings.max_utterance_seconds:
                        self.overlong = True
                        if self.live_task:
                            self.live_task.cancel()
                        self.live_queue = None
                        self.utterance.clear()
                        self.session.emit("error", {"code": "utterance_too_long", "message": "Please pause, then try a shorter sentence.", "recoverable": True})
            future = frame.metadata.get("processed")
            if future is not None and not future.done():
                future.set_result(None)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            if self.session.capture_enabled and not self.session.paused and not self.session.muted:
                if self.endpoint_task is not None:
                    self.endpoint_task.cancel()
                    self.endpoint_task = None
                    if self.capture_turn:
                        self.discard_endpoint_preview(self.capture_turn)
                        self.capture_turn.quiet_epoch += 1
                        self.capture_turn.quiet_seconds = 0
                    self.speaking = True
                    self.session.emit("speech.continued", {"reason": "unfinished_turn_resumed"})
                    await self.push_frame(frame, direction)
                    return
                self.speaking = True
                self.overlong = False
                self.utterance = bytearray(b"".join(self.preroll))
                context = self.overlap_context()
                overlap = self.context_enabled and context.agent_speaking
                if not overlap:
                    await self.session.user_speech_started()
                if self.streaming:
                    await self.close_capture()
                    self.capture_turn = CaptureTurn(self.session.generation, context, overlap=overlap,
                                                    speech_seconds=self.session.settings.vad_start_seconds)
                    if overlap:
                        self.session.emit("turn.candidate", {"awaiting_answer": context.awaiting_answer, "callback_pending": context.callback_pending})
                    self.live_queue = asyncio.Queue(maxsize=150)
                    self.live_task = self.session.spawn(self.recognize_stream(self.live_queue, self.capture_turn))
                    self.stream_packet(bytes(self.utterance))
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            if self.speaking:
                self.speaking = False
                if self.capture_turn:
                    self.capture_turn.stopped_at = time.monotonic()
                    if self.audio_observer:
                        capture = self.capture_turn
                        voice_revision = capture.voice_revision
                        self.audio_observer.observe(bytes(self.utterance[-8 * 32000:]), {
                            "source_generation": capture.generation, "revision": capture.revision,
                            "voice_revision": voice_revision, "phase": "endpoint", "overlap": capture.overlap,
                        }, current=lambda: self.capture_current(capture) and not self.speaking
                           and capture.voice_revision == voice_revision)
                delay = getattr(self.session.settings, "unfinished_turn_wait_seconds", 0.8)
                if self.context_enabled and not self.overlong and self.capture_turn and not self.capture_turn.overlap:
                    self.endpoint_task = self.session.spawn(self.decide_endpoint(self.capture_turn, bytes(self.utterance)))
                elif self.streaming and not self.overlong and delay and unfinished_transcript(getattr(self.recognition, "latest_text", "")):
                    self.session.emit("speech.endpoint_wait", {"reason": "unfinished_transcript", "extra_wait_ms": delay * 1000})
                    self.endpoint_task = self.session.spawn(self.finish_after_pause(delay))
                else:
                    await self.finish_utterance()
        await self.push_frame(frame, direction)


class AudioPipeline:
    def __init__(self, session):
        self.session = session
        self.serializer = BrowserFrameSerializer()
        self.runner = None
        self.worker = None
        self.task = None
        self.bridge = None
        self._lifecycle_lock = asyncio.Lock()

    async def start(self):
        async with self._lifecycle_lock:
            await self._start()

    async def _start(self):
        if self.task and not self.task.done():
            return
        vad = SileroVADAnalyzer(sample_rate=16000, params=VADParams(
            start_secs=self.session.settings.vad_start_seconds,
            stop_secs=self.session.settings.vad_stop_seconds,
            confidence=0.7, min_volume=0.35,
        ))
        self.bridge = UtteranceBridge(self.session)
        if (getattr(self.session.settings, "audio_turn_observation", False)
                and getattr(self.session, "transport", "browser") == "browser" and self.bridge.streaming):
            self.bridge.audio_observer = AudioTurnObserver(self.session)
            await self.bridge.audio_observer.start()
        pipeline = Pipeline([VADProcessor(vad_analyzer=vad), self.bridge])
        self.worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=16000,
            audio_out_sample_rate=self.session.output_sample_rate), idle_timeout_secs=None,
            enable_rtvi=False, enable_turn_tracking=False)
        self.runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        await self.runner.add_workers(self.worker)
        self.task = asyncio.create_task(self.runner.run())

    async def feed(self, frame):
        async with self._lifecycle_lock:
            if self.session.paused or self.session.muted or not self.session.capture_enabled:
                return
            await self._feed(frame)

    async def _feed(self, frame):
        if not self.task or self.task.done():
            raise RuntimeError("Audio pipeline is not running")
        # One packet in flight per connection gives a hard application input-queue bound.
        future = asyncio.get_running_loop().create_future()
        frame.metadata["processed"] = future
        await self.worker.queue_frame(frame)
        await asyncio.wait_for(future, timeout=2)

    async def reset_capture(self):
        # Recreating the analyzer uses public APIs and clears old partial utterances/VAD state.
        async with self._lifecycle_lock:
            await self._close()
            await self._start()

    async def close(self):
        async with self._lifecycle_lock:
            await self._close()

    def cancel_capture(self):
        if self.bridge:
            self.bridge.cancel_capture()

    async def _close(self):
        if self.bridge:
            await self.bridge.close_capture()
            if self.bridge.audio_observer:
                await self.bridge.audio_observer.close()
        if self.runner and self.task and not self.task.done():
            await self.runner.cancel()
            try:
                await asyncio.wait_for(self.task, 3)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self.task
        self.task = None
