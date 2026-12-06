"""Session state, cancellation, audible history and bounded audio scheduling."""

from __future__ import annotations

import asyncio
import contextlib
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic_ai import CancellationToken
from pydantic_ai.usage import RunUsage

from .business import BusinessTools, CallbackArguments
from .agent_configuration import (AgentConfiguration, DEFAULT_SYSTEM_PROMPT, LIVE_VOICES, REPLY_TIMING_OFFSETS,
                                  reply_timing_seconds)
from .conversation import Conversation, ConversationDeps, DemoConversation
from .filler import ACKNOWLEDGMENTS, FILLER_PHRASE_ID, FILLER_TEXT, FillerCache
from .protocol import AudioPacket, pack_audio
from .store import utc_now


AFFIRMATIONS = {"yes", "yes please", "yes that's correct", "that is correct", "that's correct", "correct", "go ahead", "please do", "confirmed",
                "بله", "بله درست است", "بله تأیید می کنم", "تأیید می کنم", "بله ثبت کنید"}
YIELD_REQUESTS = {"stop", "please stop", "stop talking", "please stop talking", "that's enough", "okay that's enough",
                  "ok that's enough", "wait", "hold on", "one moment", "give me a moment"}


class BusyError(Exception):
    pass


class BudgetError(Exception):
    pass


class PhraseBuffer:
    """Bounded phrase assembly; decimals and a few common abbreviations stay intact."""
    def __init__(self):
        self.text = ""

    def feed(self, text: str, final=False) -> list[str]:
        self.text += text
        if len(self.text) > 8000:
            raise ValueError("Assistant response exceeds the speech limit")
        phrases = []
        while self.text:
            boundary = None
            for match in re.finditer(r"[.!?]\s+" if not final else r"[.!?](?:\s+|$)", self.text):
                prefix = self.text[:match.start()+1]
                if re.search(r"\b(?:Mr|Mrs|Ms|Dr|Prof|e\.g|i\.e)\.$", prefix):
                    continue
                boundary = match.end()
                break
            if boundary is None and len(self.text.split()) > 24:
                # Prefer a clause. Forced splitting is bounded, not claimed to be prosody-aware.
                clauses = list(re.finditer(r"[,;:]\s+", self.text))
                boundary = clauses[-1].end() if clauses else self.text.rfind(" ", 0, 160)
                if boundary < 1:
                    boundary = None
            if boundary is None:
                if final:
                    phrases.append(self.text.strip())
                    self.text = ""
                break
            phrases.append(self.text[:boundary].strip())
            self.text = self.text[boundary:].lstrip()
        return [p for p in phrases if p]


@dataclass
class Phrase:
    phrase_id: int
    generation: int
    turn: int
    text: str
    sample_rate: int
    total_samples: int
    played: int = 0
    sent_samples: int = 0
    status: str = "generated"
    audio_complete: bool = True
    kind: str = "answer"


@dataclass
class Session:
    manager: "SessionManager"
    id: str
    transport: str
    mode: str
    output_sample_rate: int = 24000
    voice_provider: str = "pipeline"
    voice_model: str = ""
    live_connection: object | None = None
    generation: int = 0
    turn: int = 0
    state: str = "listening"
    muted: bool = False
    paused: bool = False
    ended: bool = False
    capture_enabled: bool = False
    capture_epoch: int = 0
    audio_connected: bool = False
    started: float = field(default_factory=time.monotonic)
    subscribers: set = field(default_factory=set)
    audio_queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=10))
    phrases: dict = field(default_factory=dict)
    completed_generations: set = field(default_factory=set)
    finished_generations: set = field(default_factory=set)
    stopped: float | None = None
    phone_started: float | None = None
    turn_task: asyncio.Task | None = None
    cancellation: CancellationToken | None = None
    active_jobs: set = field(default_factory=set)
    decision_task: asyncio.Task | None = None
    pending_decision: tuple | None = None
    latest_decision: dict | None = None
    playback_stats_generation: int = -1
    pending_callback: dict | None = None
    confirmation_authorized: bool = False
    last_end: float | None = None
    first_audio_seen: bool = False
    filler_task: asyncio.Task | None = None
    transport_warm_task: asyncio.Task | None = None
    filler_started: bool = False
    answer_audio_ready: asyncio.Event = field(default_factory=asyncio.Event)
    last_filler_at: float | None = None
    last_ack_turn: int = -2
    last_ack_choice: str | None = None
    response_started_at: float = 0
    interrupt_sent: float | None = None
    metrics: dict = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0, "decision_input_tokens": 0, "gpu_cost_usd": 0.0, "api_cost_usd": 0.0, "phone_cost_usd": 0.0, "total_cost_usd": 0.0, "estimated": True})
    pipeline: object | None = None
    clear_hooks: list = field(default_factory=list)
    background: set = field(default_factory=set)

    @property
    def settings(self):
        return self.manager.settings

    def emit(self, event_type: str, data: dict, *, turn_id=None, generation_id=None):
        event = self.manager.store.append_event(self.id, event_type, data,
            self.turn if turn_id is None else turn_id, self.generation if generation_id is None else generation_id)
        for queue in tuple(self.subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Persisted event sequence is the recovery mechanism. Slow consumers reconnect.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
                self.subscribers.discard(queue)
        return event

    def spawn(self, awaitable):
        task = asyncio.create_task(awaitable)
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    def set_state(self, state):
        if not self.ended or state == "ended":
            self.state = state
            self.emit("session.state", {"status": state, "muted": self.muted})

    def update_cost(self):
        if self.mode == "demo":
            self.metrics.update(simulated=True, total_cost_usd=0.0)
        else:
            until = self.stopped if self.stopped is not None else time.monotonic()
            self.metrics["gpu_cost_usd"] = (max(0, until - self.started) / 3600 * self.settings.gpu_hourly_usd
                                            if self.settings.speech_provider == "worker" else 0.0)
            if self.settings.speech_provider == "qwen":
                self.metrics["speech_cost_known"] = False
                self.metrics["total_excludes_speech_cost"] = True
            if self.transport == "phone":
                rate = getattr(self.settings, "phone_minute_usd", None)
                known = self.phone_started is not None and rate is not None
                self.metrics["phone_cost_known"] = known
                if known:
                    self.metrics["phone_cost_usd"] = max(1, math.ceil(max(0, until - self.phone_started) / 60)) * rate
                    self.metrics["phone_cost_basis"] = "configured_combined_rate_rounded_up_per_minute"
            self.metrics["api_cost_usd"] = (
                self.metrics["input_tokens"] * self.settings.input_million_usd
                + self.metrics["output_tokens"] * self.settings.output_million_usd
                + self.metrics["decision_input_tokens"] * self.settings.decision_million_usd
            ) / 1_000_000
            self.metrics["total_cost_usd"] = self.metrics["gpu_cost_usd"] + self.metrics["api_cost_usd"] + self.metrics["phone_cost_usd"]
            if self.voice_provider == "gpt_live":
                elapsed = max(0, until - self.live_connection.started) if self.live_connection else 0
                seconds = self.metrics.get("live_voice_seconds", elapsed)
                if self.live_connection and hasattr(self.live_connection, "usage_base"):
                    reported = self.live_connection.reported_seconds
                    seconds = self.live_connection.usage_base + (reported if reported is not None else elapsed)
                self.metrics["live_voice_cost_usd"] = seconds / 60 * self.settings.live_minute_usd
                self.metrics["total_cost_usd"] += self.metrics["live_voice_cost_usd"]
                self.metrics["playback_timing_basis"] = "webrtc_native_playback_unverified"
        self.emit("metrics.updated", self.metrics.copy())

    def check_budget(self, reserve=0.0):
        if self.mode == "demo":
            return
        self.update_cost()
        if (self.metrics["total_cost_usd"] + reserve >= self.settings.max_session_cost_usd
            or self.manager.store.total_cost() + reserve >= self.settings.max_project_cost_usd):
            raise BudgetError("The configured tracked-spend limit has been reached")

    async def interrupt(self, reason="operator", *, pause=False, preserve_capture=False):
        if self.ended:
            return
        self.generation += 1  # The gate changes before cancellation or any network await.
        cancel_capture = getattr(self.pipeline, "cancel_capture", None)
        if cancel_capture and not preserve_capture:
            cancel_capture()
        self.interrupt_sent = time.monotonic()
        self.confirmation_authorized = False
        if pause:
            self.paused = True
            self.capture_enabled = False
        self.emit("playback.clear", {"reason": reason, "generation_id": self.generation})
        while not self.audio_queue.empty():
            self.audio_queue.get_nowait()
        for phrase in self.phrases.values():
            if phrase.generation < self.generation and phrase.status == "generated":
                phrase.status = "interrupted"
        if self.cancellation is not None:
            self.cancellation.cancel()
        current = asyncio.current_task()
        if self.turn_task and self.turn_task is not current and not self.turn_task.done():
            self.turn_task.cancel()
        if self.filler_task and self.filler_task is not current and not self.filler_task.done():
            self.filler_task.cancel()
        for job in tuple(self.active_jobs):
            self.spawn(self.manager.speech.cancel(job))
        for hook in self.clear_hooks:
            self.spawn(hook(self.generation))
        self.set_state("paused" if self.paused else "listening")
        if self.voice_provider == "gpt_live" and pause:
            self.emit("live.disconnected", {})

    async def warm_decision_transport(self):
        result = await self.manager.decisions.warm_transport()
        if not self.ended:
            self.emit("turn.transport.warmed", result)

    async def resume(self):
        if self.ended:
            return
        self.paused = False
        self.muted = False
        self.capture_epoch += 1
        self.capture_enabled = True
        if self.pipeline is not None:
            await self.pipeline.reset_capture()
        self.set_state("listening")

    async def user_speech_started(self, *, preserve_capture=False):
        if self.ended or self.paused or self.muted:
            return
        await self.interrupt("caller_speech", preserve_capture=preserve_capture)
        self.emit("speech.started", {})

    async def receive_utterance(self, pcm: bytes):
        if self.ended or self.paused or self.muted or not pcm:
            return
        self.last_end = time.monotonic()
        self.emit("speech.ended", {"duration_ms": len(pcm) / 32})
        await self.start_turn(pcm=pcm)

    async def receive_transcript(self, text: str, generation: int, asr_ms: float):
        """Accept only the live capture generation that produced this final transcript."""
        if self.ended or self.paused or self.muted or generation != self.generation:
            return
        if text.strip():
            self.metrics["asr_ms"] = asr_ms
            ended = self.last_end
            await self.start_turn(text=text)
            self.last_end = ended

    async def start_turn(self, *, pcm: bytes | None = None, text: str | None = None):
        if self.ended or self.paused:
            return
        if self.turn_task and not self.turn_task.done():
            await self.interrupt("new_utterance")
        self.check_budget(reserve=0.05)
        self.turn += 1
        self.generation += 1
        self.first_audio_seen = False
        if pcm is None or self.last_end is None:
            self.last_end = time.monotonic()
        self.cancellation = CancellationToken()
        self.set_state("thinking")
        generation, cancellation = self.generation, self.cancellation
        self.turn_task = asyncio.create_task(self._run_turn(self.turn, generation, pcm, text, cancellation))
        self.background.add(self.turn_task)
        self.turn_task.add_done_callback(self.background.discard)
        def finished(task):
            if not task.cancelled() and task.exception() is None and generation == self.generation:
                self.finished_generations.add(generation)
                self._update_completed(generation)
        self.turn_task.add_done_callback(finished)

    def context(self, text: str):
        history = []
        for event in self.manager.store.events_since(self.id):
            if event["event_type"] == "transcript.final":
                history.append({"role": "caller", "text": event["data"]["text"]})
            elif event["event_type"] == "playback.progress" and event["data"].get("completed"):
                phrase = self.phrases.get((event.get("generation_id"), event["data"].get("phrase_id")))
                if phrase and phrase.kind == "answer":
                    history.append({"role": "assistant", "text": phrase.text, "audibility": "complete"})
        # The current overview is supplied separately. Repeating earlier full documents
        # in durable tool history would multiply model input on every turn.
        facts = [{"name": run["name"], "result": run["result"]} for run in self.manager.store.tool_runs(self.id)
                 if run["status"] == "succeeded" and not (run["name"] == "get_business_info"
                    and run["result"].get("topic") == "overview")]
        pending = self.pending_callback
        normalized = " ".join(re.sub(r"[.!?,؟،]+", " ", text.strip().lower().replace("\u200c", " ").replace("ي", "ی").replace("ك", "ک")).split())
        self.confirmation_authorized = bool(
            pending and normalized in AFFIRMATIONS and pending.get("readback_complete")
            and pending.get("generation") in self.completed_generations
        )
        if normalized in {"no", "no thanks", "cancel", "cancel that", "نه", "خیر", "لغو کنید"}:
            self.pending_callback = pending = None
            self.confirmation_authorized = False
        style = {"style": "neutral_concise", "playful_allowed": False}
        decision = self.latest_decision
        if self.settings.decision_adaptation and decision and decision.get("status") == "available":
            age = time.monotonic() - decision["received_monotonic"]
            if age <= 15:
                current = decision["source_turn"] == self.turn
                selected = decision.get("style", "neutral_concise")
                if current or selected in {"acknowledge_and_simplify", "neutral_concise"}:
                    style = {"style": selected, "source_turn": decision["source_turn"], "age_ms": age * 1000,
                             "playful_allowed": bool(current and decision.get("playful_allowed"))}
        return {"language": self.settings.language, "heard_history": history[-24:], "completed_tool_facts": facts[-16:],
                "pending_callback": {k: pending[k] for k in ("name", "contact", "reason")} if pending else None,
                "callback_confirmation_authorized": self.confirmation_authorized,
                "decision_adaptation": self.settings.decision_adaptation, "response_policy": style}

    async def business_info(self, topic: str):
        if self.ended:
            raise ValueError("Session has ended")
        row, _ = self.manager.store.create_tool_run(self.id, "get_business_info", {"topic": topic}, f"info:{self.turn}:{uuid.uuid4().hex}")
        self.emit("tool.started", {"tool_run_id": row["id"], "name": "get_business_info", "arguments": {"topic": topic}})
        try:
            result = self.manager.business.get_business_info(topic)
            self.manager.store.finish_tool_run(row["id"], result)
            self.emit("tool.finished", {"tool_run_id": row["id"], "name": "get_business_info", "status": "succeeded", "result": result})
            return result
        except Exception:
            self.manager.store.finish_tool_run(row["id"], None, error="Business lookup failed")
            self.emit("tool.finished", {"tool_run_id": row["id"], "name": "get_business_info", "status": "failed", "error": "Business lookup failed"})
            raise

    async def callback(self, name: str, contact: str, reason: str):
        if self.ended:
            raise ValueError("Session has ended")
        args = CallbackArguments(name=name, contact=contact, reason=reason, confirmed=True)
        details = {k: getattr(args, k) for k in ("name", "contact", "reason")}
        pending = self.pending_callback
        identical = pending and all(details[k] == pending[k] for k in details)
        if identical and self.confirmation_authorized:
            # No await between checking authorization and the atomic durable business write.
            result = self.manager.business.create_callback_request(self.id, **details, idempotency_key=pending["key"], confirmed=True)
            self.emit("tool.started", {"tool_run_id": result["tool_run_id"], "name": "create_callback_request", "arguments": details})
            self.emit("tool.finished", {"tool_run_id": result["tool_run_id"], "name": "create_callback_request", "status": "succeeded", "result": result})
            return result
        if not identical:
            pending = {**details, "key": f"callback:{uuid.uuid4().hex}"}
        # An authorization for earlier details must not authorize a changed
        # request staged later in this same model/tool run.
        self.confirmation_authorized = False
        pending["generation"] = self.generation
        pending["readback_complete"] = False
        self.pending_callback = pending
        readback = f"Please confirm: your name is {args.name}, your contact is {args.contact}, and your request is {args.reason}. Should I save this callback request?"
        if self.settings.language == "fa":
            readback = f"لطفاً تأیید کنید: نام شما {args.name}، راه ارتباطی شما {args.contact} و درخواست شما {args.reason} است. آیا درخواست تماس را ثبت کنم؟"
        pending["readback"] = readback
        return {"status": "awaiting_confirmation", "confirmation_text": readback}

    def _bound_deps(self, turn, generation, cancellation):
        def require_active():
            if self.ended or self.paused or generation != self.generation or turn != self.turn or cancellation.cancelled:
                raise asyncio.CancelledError("This turn is no longer authorized to execute tools")
        async def business_info(topic):
            require_active()
            return await self.business_info(topic)
        async def callback(name, contact, reason):
            require_active()
            return await self.callback(name, contact, reason)
        return ConversationDeps(business_info, callback)

    async def _run_turn(self, turn, generation, pcm, text, cancellation):
        usage = RunUsage()
        phrases = asyncio.Queue(maxsize=1)
        consumer = None
        filler = None
        began = time.monotonic()
        self.response_started_at = began
        self.answer_audio_ready = asyncio.Event()
        self.filler_started = False
        self.filler_task = None
        self.metrics.pop("filler_first_audio_ms", None)
        try:
            if self.voice_provider == "gpt_live":
                await self._run_live_backend(turn, generation, text, cancellation, usage)
                return
            if pcm is not None:
                self.queue_decision(pcm[-16000 * 2 * 8:], turn)
                job = f"{self.id}-{generation}-asr"
                self.active_jobs.add(job)
                try:
                    result = await self.manager.speech.transcribe(pcm, job)
                finally:
                    self.active_jobs.discard(job)
                if generation != self.generation or self.ended:
                    return
                text = result["text"].strip()
                self.metrics["asr_ms"] = (time.monotonic() - began) * 1000
            if not text or not text.strip():
                self.set_state("listening")
                return
            text = text.strip()[:4000]
            context = self.context(text)
            self.emit("transcript.final", {"text": text, "role": "user", "simulated": self.mode == "demo"}, turn_id=turn, generation_id=generation)
            normalized = " ".join(re.sub(r"[^a-z0-9' ]", " ", text.lower().replace("’", "'")).split())
            if normalized in YIELD_REQUESTS:
                self.emit("conversation.yielded", {"reason": "caller_requested_silence"}, turn_id=turn, generation_id=generation)
                self.set_state("listening")
                return
            if self.mode == "live" and self.settings.speech_provider == "qwen":
                self.queue_decision(text, turn)
            if self.mode == "demo":
                self.emit("decision.updated", {"status": "unavailable", "evidence": None, "frustration_score": None,
                    "frustration_value": None, "style": "neutral_concise", "playful_allowed": False,
                    "source_turn": turn, "age_ms": 0, "reason": "Sample text has no caller audio to evaluate.", "simulated": True})
            if (self.mode == "live" and self.transport == "browser" and self.settings.speech_provider == "qwen"
                    and getattr(self.settings, "response_filler_enabled", False) and not self.pending_callback):
                self.answer_audio_ready = asyncio.Event()
                self.filler_started = False
                self.metrics.pop("filler_first_audio_ms", None)
                filler = self.filler_task = asyncio.create_task(self._response_filler(turn, generation))
            driver = self.manager.demo if self.mode == "demo" else self.manager.conversation
            deps = self._bound_deps(turn, generation, cancellation)
            if self.mode == "live":
                context["approved_business_information"] = await deps.business_info("overview")
            consumer = asyncio.create_task(self._speak_phrases(phrases, turn, generation, context["response_policy"]))
            buffer = PhraseBuffer()
            llm_start = time.monotonic()
            first = True
            async for delta in driver.run_conversation(text, context, deps, cancellation, usage):
                if self.ended or generation != self.generation:
                    break
                if first:
                    self.metrics["llm_first_text_ms"] = (time.monotonic() - llm_start) * 1000
                    first = False
                self.emit("assistant.text.delta", {"text": delta, "simulated": self.mode == "demo"}, turn_id=turn, generation_id=generation)
                for phrase in buffer.feed(delta):
                    await self._put_phrase(phrases, phrase, consumer)
            for phrase in buffer.feed("", final=True):
                await self._put_phrase(phrases, phrase, consumer)
            await self._put_phrase(phrases, None, consumer)
            await consumer
            if generation == self.generation and not self.ended:
                if self.mode == "demo":
                    self.set_state("listening")
        except asyncio.CancelledError:
            raise
        except BudgetError:
            await self.stop("budget_limit")
        except Exception as exc:
            if generation == self.generation and not self.ended:
                # Provider exception messages can contain credentials/URLs; expose only the class.
                self.emit("error", {"code": "turn_failed", "message": f"This turn failed ({type(exc).__name__}). Please try again.", "recoverable": True})
                await self.interrupt("turn_failed")
        finally:
            if generation == self.generation:
                filler = self.filler_task
            if filler and not filler.done():
                filler.cancel()
            if filler:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await filler
                if self.filler_task is filler:
                    self.filler_task = None
            if consumer and not consumer.done():
                consumer.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await consumer
            self.metrics["input_tokens"] += usage.input_tokens
            self.metrics["output_tokens"] += usage.output_tokens
            if self.mode != "demo" and cancellation.cancelled:
                self.metrics["cancelled_usage_may_be_incomplete"] = True
            self.update_cost()

    async def _run_live_backend(self, turn, generation, text, cancellation, usage):
        live = self.live_connection
        if live is None or not text:
            return
        delegation_id = live.active_delegation
        self.emit("live.backend.request", {"text": text, "delegation_id": delegation_id}, turn_id=turn, generation_id=generation)
        context = self.context(text)
        # Captions are useful context but never proof of audible callback delivery.
        captions = {}
        for event in self.manager.store.events_since(self.id):
            if event["event_type"] == "live.caption":
                data = event["data"]
                caption = captions.setdefault(data["caption_id"], {"role": data["role"], "text": ""})
                caption["text"] = (caption["text"] + data["delta"])[-1500:]
        context["unverified_live_captions"] = list(captions.values())[-12:]
        deps = self._bound_deps(turn, generation, cancellation)
        # A local, approved read-only snapshot prevents broad requests from skipping the source.
        context["approved_business_information"] = await deps.business_info("overview")
        result = []
        began = time.monotonic()
        async for delta in self.manager.conversation.run_conversation(text, context, deps, cancellation, usage):
            if generation != self.generation or self.ended or self.paused:
                return
            if not result:
                self.metrics["llm_first_text_ms"] = (time.monotonic() - began) * 1000
            result.append(delta)
        if generation != self.generation or self.ended or self.paused:
            return
        if deps.confirmation_text:
            await live.block_for_readback()
            queue = asyncio.Queue()
            queue.put_nowait(deps.confirmation_text)
            queue.put_nowait(None)
            await self._speak_phrases(queue, turn, generation, {})
        else:
            await live.result(''.join(result), delegation_id, generation)
            self.set_state("listening")

    async def _put_phrase(self, queue, phrase, consumer):
        if consumer.done():
            await consumer
            raise RuntimeError("Speech consumer ended before all phrases were delivered")
        put = asyncio.create_task(queue.put(phrase))
        try:
            done, _ = await asyncio.wait([put, consumer], return_when=asyncio.FIRST_COMPLETED)
            if consumer in done:
                await consumer
                if not put.done():
                    raise RuntimeError("Speech consumer ended before all phrases were delivered")
            await put
        finally:
            if not put.done():
                put.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await put

    def _maybe_acknowledge(self, result, turn, generation):
        business = result.get("business_decision") or {}
        acknowledgment = business.get("acknowledgment") or {}
        choice = acknowledgment.get("choice")
        if (not getattr(self.settings, "response_acknowledgments_enabled", False)
                or getattr(self.settings, "response_filler_enabled", False)
                or self.mode != "live" or self.transport != "browser" or self.settings.speech_provider != "qwen"
                or self.ended or self.paused or self.muted or self.state != "thinking"
                or turn != self.turn or generation != self.generation
                or result.get("source_turn") != turn or business.get("source_turn") != turn
                or business.get("status") != "available" or business.get("input_kind") != "transcript"
                or self.pending_callback or self.answer_audio_ready.is_set() or self.filler_task is not None
                or (business.get("intent") or {}).get("choice") in {"callback", "human_handoff"}
                or (business.get("human_requested") or {}).get("probability_yes", 1) >= .5
                or choice not in ACKNOWLEDGMENTS or acknowledgment.get("confidence", 0) < .85
                or acknowledgment.get("probabilities", {}).get(choice, 0) < .85
                or self.last_ack_turn == turn - 1 or self.last_ack_choice == choice
                or self.last_filler_at is not None and time.monotonic() - self.last_filler_at
                    < self.settings.response_acknowledgment_cooldown_seconds):
            return
        wave = self.manager.filler.acknowledgments.get(choice)
        if wave is None:
            return
        self.emit("acknowledgment.selected", {"choice": choice, "text": ACKNOWLEDGMENTS[choice],
            "source_turn": turn, "source": "decision-model", "probability": acknowledgment["probabilities"][choice]},
            turn_id=turn, generation_id=generation)
        self.filler_task = self.spawn(self._response_filler(turn, generation, wave=wave,
            text=ACKNOWLEDGMENTS[choice], choice=choice))

    async def _response_filler(self, turn, generation, *, wave=None, text=FILLER_TEXT, choice=None):
        if choice:
            delay = max(0, self.response_started_at + self.settings.response_acknowledgment_delay_seconds - time.monotonic())
            cooldown = self.settings.response_acknowledgment_cooldown_seconds
        else:
            delay = getattr(self.settings, "response_filler_delay_seconds", .7)
            cooldown = getattr(self.settings, "response_filler_cooldown_seconds", 20)
            wave = self.manager.filler.wave
        await asyncio.sleep(delay)
        if (wave is None or self.ended or self.paused or self.muted or generation != self.generation
                or self.answer_audio_ready.is_set() or self.pending_callback
                or self.last_filler_at is not None and time.monotonic() - self.last_filler_at < cooldown):
            return
        self.filler_started = True
        self.last_filler_at = time.monotonic()
        if choice:
            self.last_ack_turn, self.last_ack_choice = turn, choice
        phrase = Phrase(FILLER_PHRASE_ID, generation, turn, text, wave.sample_rate,
                        len(wave.pcm) // 2, kind="filler")
        self.phrases[(generation, FILLER_PHRASE_ID)] = phrase
        self.emit("filler.started", {"phrase_id": FILLER_PHRASE_ID, "text": text,
                  "purpose": "contextual_acknowledgment" if choice else "stock_hold", "choice": choice,
                  "total_samples": phrase.total_samples, "sample_rate": wave.sample_rate},
                  turn_id=turn, generation_id=generation)
        packet_samples = wave.sample_rate // 50
        for sequence, offset in enumerate(range(0, phrase.total_samples, packet_samples)):
            if self.ended or self.paused or self.muted or generation != self.generation:
                return
            pcm = wave.pcm[offset * 2:(offset + packet_samples) * 2]
            packet = AudioPacket(kind=2, generation=generation, phrase=FILLER_PHRASE_ID,
                                 sequence=sequence, sample_offset=offset, sample_rate=wave.sample_rate,
                                 pcm=pcm, flags=1 if offset + len(pcm) // 2 == phrase.total_samples else 0)
            await asyncio.wait_for(self.audio_queue.put(packet), timeout=3)

    async def _finish_filler_before_answer(self, generation):
        if generation != self.generation:
            raise asyncio.CancelledError("Stale answer")
        self.answer_audio_ready.set()
        filler = self.filler_task
        if filler and filler is not asyncio.current_task():
            if not filler.done() and not self.filler_started:
                filler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await filler

    async def _speak_phrases(self, queue, turn, generation, policy):
        phrase_id = 0
        while True:
            text = await queue.get()
            if text is None or self.ended or generation != self.generation:
                return
            phrase_id += 1
            # Never pass arbitrary model tags to the speech model.
            allowed = {"chuckle", "laugh"} if policy.get("playful_allowed") else set()
            text = re.sub(r"\[([^\]]+)\]", lambda m: m[0] if m[1] in allowed else "", text).strip()
            if not text:
                continue
            if self.settings.speech_provider == "qwen" and hasattr(self.manager.speech, "stream_synthesize"):
                await self._stream_phrase(text, phrase_id, turn, generation)
                self.update_cost()
                continue
            if self.mode == "demo":
                self.phrases[(generation, phrase_id)] = Phrase(phrase_id, generation, turn, text, 24000, 0, status="displayed")
                self.emit("assistant.phrase.ready", {"phrase_id": phrase_id, "text": text, "sample_rate": 24000,
                    "total_samples": 0, "simulated": True, "confirmation": bool(self.pending_callback)}, turn_id=turn, generation_id=generation)
                continue
            job = f"{self.id}-{generation}-tts-{phrase_id}"
            self.active_jobs.add(job)
            started = time.monotonic()
            try:
                wave = await self.manager.speech.synthesize(text, job)
            finally:
                self.active_jobs.discard(job)
            if self.ended or generation != self.generation:
                return  # A late GPU result is discarded; do not wait on an abandoned queue.
            if phrase_id == 1:
                self.metrics["tts_first_phrase_ms"] = (time.monotonic() - started) * 1000
            await self._finish_filler_before_answer(generation)
            phrase = Phrase(phrase_id, generation, turn, text, wave.sample_rate, len(wave.pcm) // 2)
            self.phrases[(generation, phrase_id)] = phrase
            self.emit("assistant.phrase.ready", {"phrase_id": phrase_id, "text": text, "sample_rate": wave.sample_rate,
                "total_samples": phrase.total_samples}, turn_id=turn, generation_id=generation)
            self.set_state("speaking")
            samples_per_packet = wave.sample_rate // 50
            for sequence, offset in enumerate(range(0, phrase.total_samples, samples_per_packet)):
                if self.ended or generation != self.generation:
                    break
                chunk = wave.pcm[offset * 2:(offset + samples_per_packet) * 2]
                final = offset + len(chunk) // 2 >= phrase.total_samples
                packet = AudioPacket(kind=2, generation=generation, phrase=phrase_id, sequence=sequence,
                    sample_offset=offset, sample_rate=wave.sample_rate, pcm=chunk, flags=1 if final else 0)
                await asyncio.wait_for(self.audio_queue.put(packet), timeout=3)
            self.update_cost()

    async def _stream_phrase(self, text, phrase_id, turn, generation):
        """Forward provider PCM immediately; certify completion only at native EOF."""
        job = f"{self.id}-{generation}-tts-{phrase_id}"
        self.active_jobs.add(job)
        started = time.monotonic()
        rate = self.output_sample_rate
        packet_bytes = rate // 50 * 2
        pending = bytearray()
        phrase = None
        offset, sequence = 0, 0
        async def enqueue(pcm, final=False):
            nonlocal offset, sequence
            if self.ended or generation != self.generation:
                raise asyncio.CancelledError("Stale synthesis")
            packet = AudioPacket(kind=2, generation=generation, phrase=phrase_id, sequence=sequence,
                                 sample_offset=offset, sample_rate=rate, pcm=pcm, flags=1 if final else 0)
            await asyncio.wait_for(self.audio_queue.put(packet), timeout=3)
            offset += len(pcm) // 2
            sequence += 1
        try:
            async with contextlib.aclosing(self.manager.speech.stream_synthesize(text, job)) as stream:
                async for chunk in stream:
                    if self.ended or generation != self.generation:
                        return
                    if not chunk or len(chunk) % 2:
                        raise ValueError("Invalid streaming speech PCM")
                    if phrase is None:
                        first_chunk_ms = (time.monotonic() - started) * 1000
                        await self._finish_filler_before_answer(generation)
                        phrase = Phrase(phrase_id, generation, turn, text, rate, 0, audio_complete=False)
                        self.phrases[(generation, phrase_id)] = phrase
                        self.emit("assistant.phrase.ready", {"phrase_id": phrase_id, "text": text, "sample_rate": rate,
                                  "total_samples": None, "streaming": True}, turn_id=turn, generation_id=generation)
                        if phrase_id == 1:
                            self.metrics["tts_first_chunk_ms"] = first_chunk_ms
                        self.set_state("speaking")
                    pending.extend(chunk)
                    # Reserve only one 20-ms packet so the actual last packet can carry EOF.
                    while len(pending) > packet_bytes:
                        pcm = bytes(pending[:packet_bytes])
                        del pending[:packet_bytes]
                        await enqueue(pcm)
            if self.ended or generation != self.generation:
                return
            if phrase is None or not pending:
                raise ValueError("Empty streamed speech")
            phrase.total_samples = offset + len(pending) // 2
            phrase.audio_complete = True
            self.emit("assistant.phrase.completed", {"phrase_id": phrase_id, "total_samples": phrase.total_samples},
                      turn_id=turn, generation_id=generation)
            await enqueue(bytes(pending), final=True)
        finally:
            self.active_jobs.discard(job)

    def _update_completed(self, generation):
        phrases = [p for p in self.phrases.values() if p.generation == generation and p.kind == "answer"]
        # Completion is allowed only when synthesis/text have ended AND every phrase is heard.
        expected_status = "displayed" if self.mode == "demo" else "heard"
        if phrases and all(p.status == expected_status for p in phrases) and generation in self.finished_generations:
            self.completed_generations.add(generation)
            pending = self.pending_callback
            if pending and pending.get("generation") == generation:
                spoken = " ".join(" ".join(p.text.split()) for p in sorted(phrases, key=lambda p: p.phrase_id))
                readback = " ".join(pending.get("readback", "").split())
                pending["readback_complete"] = bool(readback and readback in spoken)
            if self.generation == generation and not self.ended:
                self.set_state("listening")

    async def playback_progress(self, data: dict):
        generation, phrase_id = data.get("generation_id"), data.get("phrase_id")
        if generation != self.generation or self.ended:
            return
        phrase = self.phrases.get((generation, phrase_id))
        samples = data.get("samples_played")
        if not phrase or type(samples) is not int or not phrase.played <= samples <= phrase.sent_samples:
            return
        if phrase.status == "heard":
            return  # Duplicate acknowledgements are not duplicate audible history.
        first_filler_audio = phrase.kind == "filler" and not phrase.played and samples > 0
        phrase.played = samples
        completed = phrase.audio_complete and data.get("completed") is True and samples == phrase.total_samples
        if completed:
            phrase.status = "heard"
        if phrase.kind == "filler":
            if first_filler_audio and self.last_end is not None:
                self.metrics["filler_first_audio_ms"] = (time.monotonic() - self.last_end) * 1000
            if completed:
                self.emit("filler.completed", {"phrase_id": phrase_id, "samples_played": samples},
                          generation_id=generation)
            self.update_cost()
            return
        if samples and not self.first_audio_seen and self.last_end is not None:
            self.first_audio_seen = True
            self.metrics["first_audio_ms"] = (time.monotonic() - self.last_end) * 1000
            self.metrics["playback_timing_basis"] = "server_eos_to_client_ack_received_upper_bound"
        self.emit("playback.progress", {"generation_id": generation, "phrase_id": phrase_id,
            "samples_played": samples, "completed": completed, "client_time_ms": data.get("client_time_ms")})
        self._update_completed(generation)
        self.update_cost()

    def playback_cleared(self, data: dict):
        if data.get("generation_id") == self.generation and self.interrupt_sent:
            self.metrics["playback_stop_ms"] = (time.monotonic() - self.interrupt_sent) * 1000
            self.interrupt_sent = None
            self.update_cost()

    def playback_stats(self, data: dict):
        if self.ended or data["generation_id"] != self.generation:
            return
        if self.playback_stats_generation == self.generation:
            if data["underrun_events"] < self.metrics.get("playback_underrun_events", 0):
                return
            if data["underrun_frames"] < self.metrics.get("playback_underrun_frames", 0):
                return
        self.playback_stats_generation = self.generation
        self.metrics.update(playback_underrun_events=data["underrun_events"], playback_underrun_frames=data["underrun_frames"],
                            playback_underrun_ms=data["underrun_frames"] / data["sample_rate"] * 1000,
                            playback_quality_basis="client_worklet_starvation_not_physical_output")
        self.emit("metrics.updated", self.metrics.copy())

    def queue_decision(self, pcm, turn):
        context = []
        for event in self.manager.store.events_since(self.id):
            if event["event_type"] == "transcript.final":
                context.append({"role": "caller", "text": event["data"]["text"]})
            elif event["event_type"] == "playback.progress" and event["data"].get("completed"):
                phrase = self.phrases.get((event.get("generation_id"), event["data"].get("phrase_id")))
                if phrase and phrase.kind == "answer":
                    context.append({"role": "assistant", "text": phrase.text})
        context = context[-4:]
        self.pending_decision = (pcm, turn, context, self.generation)
        if not self.decision_task or self.decision_task.done():
            self.decision_task = asyncio.create_task(self._decision_loop())

    async def _decision_loop(self):
        while self.pending_decision and not self.ended:
            pcm, turn, context, generation = self.pending_decision
            self.pending_decision = None
            try:
                request = (self.manager.decisions.decide_transcript(pcm, turn, context)
                           if isinstance(pcm, str) else self.manager.decisions.decide_audio(pcm, 16000, turn, context))
                result = await asyncio.wait_for(request,
                                                self.settings.decision_deadline_seconds + 0.15)
            except (Exception, asyncio.TimeoutError):
                result = {"status": "unavailable", "evidence": None, "frustration_score": None,
                    "frustration_value": None, "style": "neutral_concise", "playful_allowed": False,
                    "source_turn": turn, "age_ms": 0, "reason": "Audio decision unavailable"}
            if self.ended:
                return
            self.metrics["decision_input_tokens"] += max(0, int(result.pop("input_tokens", 0)))
            result["source_turn"] = turn
            self.latest_decision = {**result, "received_monotonic": time.monotonic()}
            self.emit("decision.updated", result, turn_id=turn)
            self._maybe_acknowledge(result, turn, generation)
            self.update_cost()

    async def stop(self, reason="operator"):
        if self.ended:
            return
        self.stopped = time.monotonic()
        await self.interrupt(reason, pause=True)
        if self.live_connection:
            await self.live_connection.close()
        self.update_cost()
        self.ended = True
        self.state = "ended"
        self.pending_decision = None
        if self.decision_task and not self.decision_task.done():
            self.decision_task.cancel()
        self.manager.filler.cancel_pending()
        self.manager.store.end_session(self.id, reason)
        self.emit("session.ended", {"reason": reason})
        self.manager.session_finished(self)
        if self.transport_warm_task and not self.transport_warm_task.done():
            self.transport_warm_task.cancel()
            await asyncio.gather(self.transport_warm_task, return_exceptions=True)
        if self.pipeline:
            await self.pipeline.close()
            self.pipeline = None


class SessionManager:
    def __init__(self, settings, store, speech, decisions, conversation=None):
        self.settings, self.store, self.speech, self.decisions = settings, store, speech, decisions
        self.filler = FillerCache(speech)
        self.business = BusinessTools(store, settings.business_path)
        self.file_business_info = self.business.info
        self.conversation = conversation or Conversation(settings)
        # Server defaults that panel choices are expressed relative to.
        self.base_vad_stop_seconds = settings.vad_stop_seconds
        saved = store.load_agent_configuration()
        self.agent_configuration = AgentConfiguration.model_validate(saved) if saved else AgentConfiguration(
            language=settings.language, system_prompt=settings.system_prompt or DEFAULT_SYSTEM_PROMPT,
            voice=settings.live_voice if settings.live_voice in LIVE_VOICES else "marin")
        self.applied_variant = "live"
        self._apply_configuration()
        self.demo = DemoConversation()
        self.sessions = {}
        self.lock = asyncio.Lock()
        self.monitor_task = None
        self.summary_tasks = {}
        self.summary_lock = asyncio.Lock()

    def _business_info(self, config: AgentConfiguration) -> tuple[dict, Path]:
        if not config.has_operator_knowledge:
            return self.file_business_info, Path(self.settings.business_path)
        info = {"name": config.business_name, "sample_data": False,
                "description": "Business documents supplied by the operator in Configuration.",
                "documents": [{"title": doc.title, "text": doc.text} for doc in config.documents]}
        if config.opening_hours:
            info["hours"] = config.opening_hours
        return info, Path('panel-documents')

    def _apply_configuration(self, config: AgentConfiguration | None = None, variant: str = "live"):
        config = config or self.agent_configuration
        previous_language = self.settings.language
        self.settings.language = config.language
        self.settings.system_prompt = config.conversation_preferences()
        self.settings.live_voice = config.voice
        self.settings.vad_stop_seconds = reply_timing_seconds(config.reply_timing, self.base_vad_stop_seconds)
        if previous_language != config.language:
            self.settings.qwen_tts_voice = 'qwen-audio-3.1-tts-flash-ava_fa' if config.language == 'fa' else 'Emily_v3.1'
        if isinstance(self.conversation, Conversation):
            self.conversation._agent = None
        self.business.info, self.business.business_path = self._business_info(config)
        changed = self.applied_variant != variant or variant == "draft"
        self.applied_variant = variant
        return changed

    def _reset_filler(self):
        self.filler.cancel_pending()
        self.filler = FillerCache(self.speech)

    def _active(self) -> bool:
        return any(not session.ended for session in self.sessions.values())

    def draft(self) -> AgentConfiguration | None:
        record = self.store.load_configuration_draft()
        if not record:
            return None
        try:
            return AgentConfiguration.model_validate({**record["configuration"], "revision": self.agent_configuration.revision})
        except ValueError:
            return None

    def configuration_view(self):
        live = self.agent_configuration
        record = self.store.load_configuration_draft()
        draft = self.draft()
        info, path = self._business_info(live)
        return {"configuration": live.model_dump(),
                "draft": draft.model_dump() if draft else None,
                "draft_updated_at": record["updated_at"] if record and draft else None,
                "default_system_prompt": DEFAULT_SYSTEM_PROMPT,
                "voices": list(LIVE_VOICES),
                "reply_timing_seconds": {choice: reply_timing_seconds(choice, self.base_vad_stop_seconds) for choice in REPLY_TIMING_OFFSETS},
                "history": self.store.configuration_history(),
                "active_session": self._active(),
                "source": {"name": info["name"], "sample_data": info.get("sample_data", False), "filename": path.name}}

    async def update_configuration(self, config: AgentConfiguration):
        """Publish directly (used by the API's legacy save and by tests)."""
        async with self.lock:
            if self._active():
                raise BusyError("End the active conversation before saving configuration.")
            saved = self.store.save_agent_configuration(config.model_dump(), previous=self.agent_configuration.model_dump())
            self.agent_configuration = AgentConfiguration.model_validate(saved)
            self._apply_configuration()
            self._reset_filler()
            return self.configuration_view()

    async def save_draft(self, config: AgentConfiguration):
        """Keep edits away from callers until they are published."""
        async with self.lock:
            live = self.agent_configuration
            if config.revision != live.revision:
                raise ValueError("A newer version went live in another window. Reload before editing.")
            previous = {(d.title, d.text): d.updated_at for d in (self.draft() or live).documents}
            known = {(d.title, d.text): d.updated_at for d in live.documents}
            now = utc_now()
            documents = [doc.model_copy(update={"updated_at": previous.get((doc.title, doc.text)) or known.get((doc.title, doc.text)) or now})
                         for doc in config.documents]
            config = config.model_copy(update={"documents": documents})
            if config.content() == live.content():
                self.store.discard_configuration_draft()
            else:
                self.store.save_configuration_draft(config.model_dump(exclude={"revision"}), live.revision)
            return self.configuration_view()

    async def discard_draft(self):
        async with self.lock:
            self.store.discard_configuration_draft()
            return self.configuration_view()

    async def publish(self, expected_revision: int):
        async with self.lock:
            if self._active():
                raise BusyError("End the active conversation before going live.")
            draft = self.draft()
            if draft is None:
                raise ValueError("There are no changes to put live.")
            if expected_revision != self.agent_configuration.revision:
                raise ValueError("A newer version went live in another window. Reload before going live.")
            saved = self.store.save_agent_configuration(draft.model_dump(), clear_draft=True, previous=self.agent_configuration.model_dump())
            self.agent_configuration = AgentConfiguration.model_validate(saved)
            self._apply_configuration()
            self._reset_filler()
            return self.configuration_view()

    async def restore_previous(self, expected_revision: int):
        """Put the previous published version live again, as a new revision."""
        async with self.lock:
            if self._active():
                raise BusyError("End the active conversation before switching versions.")
            live = self.agent_configuration
            if expected_revision != live.revision:
                raise ValueError("A newer version went live in another window. Reload first.")
            previous = next((item for item in self.store.configuration_history(50) if item["revision"] < live.revision), None)
            data = self.store.configuration_revision(previous["revision"]) if previous else None
            if data is None:
                raise ValueError("There is no previous version to switch back to.")
            draft = self.draft()
            restored = AgentConfiguration.model_validate({**data, "revision": live.revision})
            saved = self.store.save_agent_configuration(restored.model_dump(), previous=live.model_dump())
            self.agent_configuration = AgentConfiguration.model_validate(saved)
            if draft is not None:
                rebased = draft.model_copy(update={"revision": self.agent_configuration.revision})
                if rebased.content() == self.agent_configuration.content():
                    self.store.discard_configuration_draft()
                else:
                    self.store.save_configuration_draft(rebased.model_dump(exclude={"revision"}), self.agent_configuration.revision)
            self._apply_configuration()
            self._reset_filler()
            return self.configuration_view()

    def session_finished(self, session):
        """A draft test never outlives its session; callers always get the live version."""
        if self.applied_variant == "draft" and not self._active():
            self._apply_configuration()
            self._reset_filler()

    def conversations(self, limit: int = 100) -> dict:
        calls = self.store.conversation_overview(limit)
        questions: dict[str, dict] = {}
        for call in calls:
            if not call["needs_review"]:
                continue
            for item in call["unanswered"]:
                key = item.strip().lower()
                entry = questions.setdefault(key, {"question": item.strip(), "calls": 0, "session_ids": []})
                entry["calls"] += 1
                entry["session_ids"].append(call["session_id"])
        return {"conversations": calls, "unanswered_questions": sorted(questions.values(), key=lambda q: -q["calls"])[:20],
                "counts": {"needs_review": sum(c["needs_review"] for c in calls), "all": len(calls),
                           "callbacks": sum(1 for c in calls if c["callbacks"])}}

    def usage(self) -> dict:
        now = datetime.now(timezone.utc)
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        return {"month_cost_usd": self.store.cost_since(month), "project_cost_usd": self.store.total_cost(),
                "project_budget_usd": self.settings.max_project_cost_usd, "session_budget_usd": self.settings.max_session_cost_usd,
                "speech_cost_excluded": self.settings.speech_provider == "qwen", "estimated": True}

    async def create(self, transport="browser", mode=None, sample_rate=24000, voice_provider=None, voice_model=None, variant="live", language=None):
        async with self.lock:
            if self._active():
                raise BusyError("One conversation is already active. Stop it before starting another.")
            mode = mode or self.settings.mode
            selected = (voice_provider or self.settings.voice_provider) if mode == "live" and transport == "browser" else "pipeline"
            if selected not in {"pipeline", "gpt_live"}:
                raise ValueError("Invalid voice provider")
            if mode == "live" and self.store.total_cost() >= self.settings.max_project_cost_usd:
                raise BudgetError("Project tracked-spend limit reached")
            draft = self.draft() if variant == "draft" and transport == "browser" else None
            if variant == "draft" and draft is None:
                raise ValueError("There are no draft changes to try. Edit Knowledge or Agent first.")
            tested = draft or self.agent_configuration
            override = language if transport == "browser" and language in {"fa", "en"} and language != tested.language else None
            if override:
                # Applied like a draft: this session only, restored when it ends.
                tested = tested.model_copy(update={"language": override})
            if self._apply_configuration(tested, "draft" if draft or override else "live"):
                self._reset_filler()
            model = voice_model or self.settings.live_model
            session_id = uuid.uuid4().hex
            config = {**self.settings.safe_config(), "voice_provider": selected, "live_model": model,
                      "configuration_revision": self.agent_configuration.revision,
                      "configuration_variant": "draft" if draft else "live", "language_override": override,
                      "manner": tested.manner, "reply_timing": tested.reply_timing,
                      "business_document_titles": [doc.title for doc in tested.documents],
                      "business_name": self.business.info["name"], "business_sample_data": self.business.info.get("sample_data", False),
                      "business_source": self.business.business_path.name}
            try:
                self.store.create_session(session_id, transport, mode, config)
            except BaseException:
                self._apply_configuration()
                raise
            session = Session(self, session_id, transport, mode, output_sample_rate=sample_rate)
            session.voice_provider, session.voice_model = selected, model
            self.sessions[session_id] = session
            if (selected == "pipeline" and mode == "live" and transport == "browser" and self.settings.speech_provider == "qwen"
                    and getattr(self.settings, "response_filler_enabled", False)
                    and hasattr(self.speech, "stream_synthesize")):
                self.filler.start()
            elif (selected == "pipeline" and mode == "live" and transport == "browser" and self.settings.speech_provider == "qwen"
                    and getattr(self.settings, "response_acknowledgments_enabled", False)
                    and hasattr(self.speech, "stream_synthesize")):
                self.filler.start_acknowledgments()
            if (selected == "pipeline" and mode == "live" and transport == "browser" and self.settings.speech_provider == "qwen"
                    and getattr(self.settings, "context_aware_turn_taking", False)
                    and hasattr(self.decisions, "warm_transport")):
                session.transport_warm_task = session.spawn(session.warm_decision_transport())
            session.emit("session.ready", {"mode": mode, "transport": transport, "output_sample_rate": sample_rate,
                "status": "listening", "config": config})
            if not self.monitor_task or self.monitor_task.done():
                self.monitor_task = asyncio.create_task(self.monitor())
            return session

    async def monitor(self):
        try:
            while True:
                await asyncio.sleep(1)
                for session in tuple(self.sessions.values()):
                    if session.ended:
                        continue
                    if time.monotonic() - session.started >= self.settings.max_session_seconds:
                        await session.stop("duration_limit")
                        continue
                    try:
                        session.check_budget()
                    except BudgetError:
                        await session.stop("budget_limit")
        except asyncio.CancelledError:
            pass

    async def summary(self, session_id):
        record = self.store.get_session(session_id)
        if not record:
            raise KeyError("Unknown session")
        if record["status"] != "ended":
            raise ValueError("End the conversation before generating its summary")
        if record.get("summary"):
            return record["summary"]
        if session_id in self.summary_tasks:
            return await asyncio.shield(self.summary_tasks[session_id])

        async def generate():
            async with self.summary_lock:
                usage = RunUsage()
                driver = self.demo if record["mode"] == "demo" else self.conversation
                session = self.sessions.get(session_id)
                current_record = self.store.get_session(session_id)
                if record["mode"] == "live" and (
                    self.store.total_cost() + 0.06 >= self.settings.max_project_cost_usd
                    or current_record["total_cost_usd"] + 0.06 >= self.settings.max_session_cost_usd
                ):
                    raise BudgetError("No summary budget remains")
                evidence = self.store.export_session(session_id)
                evidence["events"] = [e for e in evidence["events"] if e["event_type"] in {
                    "transcript.final", "assistant.phrase.ready", "playback.progress", "playback.clear", "tool.finished", "session.ended"
                }][-400:]
                succeeded = False
                try:
                    result = await driver.summarize(evidence, usage)
                    self.store.save_summary(session_id, result)
                    succeeded = True
                    if session:
                        session.emit("summary.ready", {"summary": result})
                    return result
                finally:
                    if session:
                        session.metrics["input_tokens"] += usage.input_tokens
                        session.metrics["output_tokens"] += usage.output_tokens
                        if not succeeded and record["mode"] == "live":
                            session.metrics["summary_usage_may_be_incomplete"] = True
                        session.update_cost()
                    elif record["mode"] == "live":
                        # Ended sessions remain summarizable after process restart.
                        previous = next((e["data"] for e in reversed(self.store.events_since(session_id)) if e["event_type"] == "metrics.updated"), {})
                        cost = (usage.input_tokens * self.settings.input_million_usd + usage.output_tokens * self.settings.output_million_usd) / 1_000_000
                        metrics = {**previous, "input_tokens": previous.get("input_tokens", 0) + usage.input_tokens,
                            "output_tokens": previous.get("output_tokens", 0) + usage.output_tokens,
                            "api_cost_usd": previous.get("api_cost_usd", 0) + cost,
                            "total_cost_usd": current_record["total_cost_usd"] + cost,
                            "estimated": True, "summary_usage_may_be_incomplete": not succeeded}
                        self.store.append_event(session_id, "metrics.updated", metrics)

        task = asyncio.create_task(generate())
        self.summary_tasks[session_id] = task
        def completed(done):
            if self.summary_tasks.get(session_id) is done:
                self.summary_tasks.pop(session_id, None)
            if not done.cancelled():
                done.exception()  # A disconnected requester must not orphan an exception.
        task.add_done_callback(completed)
        return await asyncio.shield(task)

    async def close(self):
        pending = []
        for session in self.sessions.values():
            await session.stop("server_shutdown")
            for task in [session.turn_task, session.decision_task, *session.background]:
                if task and task is not asyncio.current_task():
                    if not task.done():
                        task.cancel()
                    pending.append(task)
        for task in self.summary_tasks.values():
            task.cancel()
            pending.append(task)
        if self.monitor_task:
            self.monitor_task.cancel()
            pending.append(self.monitor_task)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self.summary_tasks.clear()
        await self.filler.close()
        await self.speech.close()
        await self.decisions.close()
