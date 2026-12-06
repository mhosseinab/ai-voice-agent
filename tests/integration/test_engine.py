from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pydantic_ai import CancellationToken
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from voice_agent.config import Settings
from voice_agent.conversation import Conversation, ConversationDeps
from voice_agent.engine import BudgetError, Phrase, PhraseBuffer, SessionManager
from voice_agent.speech import Waveform
from voice_agent.store import Store


class FakeSpeech:
    def __init__(self):
        self.cancelled = []
        self.calls = []
        self.closed = False

    async def transcribe(self, pcm, job):
        return {"text": "What services do you offer?"}

    async def synthesize(self, text, job):
        self.calls.append((text, job))
        return Waveform(bytes(960), 24000, 1)

    async def cancel(self, job):
        self.cancelled.append(job)

    async def close(self):
        self.closed = True


class FakeDecisions:
    async def decide_audio(self, pcm, sample_rate, turn, context):
        return {"status": "unavailable", "evidence": None, "frustration_score": None,
                "frustration_value": None, "style": "neutral_concise", "playful_allowed": False,
                "source_turn": turn, "age_ms": 0, "input_tokens": 0}

    async def close(self):
        pass


class FakeConversation:
    def __init__(self):
        self.summary_calls = 0
        self.contexts = []
        self.deps = None

    async def run_conversation(self, text, context, deps, cancellation, usage):
        self.contexts.append(context)
        self.deps = deps
        if context.get("callback_confirmation_authorized"):
            value = context["pending_callback"]
            await deps.callback(value["name"], value["contact"], value["reason"])
        yield "I can help with that. "

    async def summarize(self, evidence, usage):
        self.summary_calls += 1
        usage.input_tokens += 100
        usage.output_tokens += 20
        await asyncio.sleep(0)
        return {"customer_request": "Test", "actions_taken": [], "outcome": "Test", "unresolved_items": [], "next_steps": []}


@pytest_asyncio.fixture
async def setup():
    settings = Settings(_env_file=None, mode="live", gpu_hourly_usd=0)
    store = Store(":memory:")
    speech, decisions, conversation = FakeSpeech(), FakeDecisions(), FakeConversation()
    manager = SessionManager(settings, store, speech, decisions, conversation)
    session = await manager.create()
    yield SimpleNamespace(settings=settings, store=store, speech=speech, decisions=decisions, conversation=conversation, manager=manager, session=session)
    await manager.close()
    store.close()


async def finish_turn(session):
    task = session.turn_task
    await asyncio.wait_for(task, 1)
    await asyncio.sleep(0)  # Allow the completion callback to run.


@pytest.mark.asyncio
async def test_streamed_pcm_starts_before_provider_eof_and_readback_waits_for_real_completion(setup):
    session = setup.session
    setup.settings.speech_provider = "qwen"
    release = asyncio.Event()
    async def stream(text, job):
        yield bytes(1920)
        await release.wait()
        yield bytes(960)
    setup.speech.stream_synthesize = stream
    session.pending_callback = {"generation": session.generation, "readback": "Is that correct?", "readback_complete": False}
    queue = asyncio.Queue()
    await queue.put("Is that correct?")
    await queue.put(None)
    task = asyncio.create_task(session._speak_phrases(queue, 1, session.generation, {}))
    first = await asyncio.wait_for(session.audio_queue.get(), .5)
    assert first.pcm and not first.flags and not release.is_set()
    phrase = session.phrases[(session.generation, 1)]
    assert not phrase.audio_complete
    phrase.sent_samples = len(first.pcm) // 2
    await session.playback_progress({"generation_id": session.generation, "phrase_id": 1, "samples_played": phrase.sent_samples, "completed": True})
    assert phrase.status != "heard" and not session.pending_callback["readback_complete"]
    release.set()
    await asyncio.wait_for(task, 1)
    packets = []
    while not session.audio_queue.empty():
        packets.append(session.audio_queue.get_nowait())
    assert packets[-1].flags == 1 and phrase.audio_complete
    assert phrase.total_samples == 1440
    phrase.sent_samples = phrase.total_samples
    session.finished_generations.add(session.generation)
    await session.playback_progress({"generation_id": session.generation, "phrase_id": 1, "samples_played": phrase.sent_samples, "completed": True})
    assert phrase.status == "heard" and session.pending_callback["readback_complete"]


@pytest.mark.asyncio
async def test_streaming_interruption_closes_provider_and_never_certifies_partial_phrase(setup):
    session = setup.session
    setup.settings.speech_provider = "qwen"
    closed = asyncio.Event()
    async def stream(text, job):
        try:
            yield bytes(1920)
            await asyncio.Event().wait()
        finally:
            closed.set()
    setup.speech.stream_synthesize = stream
    queue = asyncio.Queue()
    await queue.put("A reply that will be interrupted.")
    session.turn_task = asyncio.create_task(session._speak_phrases(queue, 1, session.generation, {}))
    await asyncio.wait_for(session.audio_queue.get(), .5)
    old = session.generation
    await session.interrupt()
    with pytest.raises(asyncio.CancelledError):
        await session.turn_task
    assert closed.is_set() and session.generation > old and session.audio_queue.empty()
    assert session.phrases[(old, 1)].status == "interrupted"
    assert not any(e["event_type"] == "assistant.phrase.completed" for e in setup.store.events_since(session.id))


@pytest.mark.asyncio
async def test_explicit_request_for_silence_yields_without_model_or_business_tools(setup):
    await setup.session.start_turn(text="Okay, that's enough.")
    await finish_turn(setup.session)
    assert not setup.conversation.contexts
    assert not setup.speech.calls
    assert not setup.store.tool_runs(setup.session.id)
    assert any(e["event_type"] == "conversation.yielded" for e in setup.store.events_since(setup.session.id))
    assert setup.session.state == "listening"


async def mark_readback_heard(session):
    readback = session.pending_callback["readback"]
    generation = session.generation
    phrase = Phrase(1, generation, session.turn, readback, 24000, 480, sent_samples=480)
    session.phrases[(generation, 1)] = phrase
    session.finished_generations.add(generation)
    await session.playback_progress({"generation_id": generation, "phrase_id": 1, "samples_played": 480, "completed": True})


def test_phrase_buffer_preserves_email_decimal_and_abbreviation_across_stream_chunks():
    buffer = PhraseBuffer()
    assert buffer.feed("My contact is alex.") == []
    assert buffer.feed("smith@example.") == []
    assert buffer.feed("com and my budget is 10.") == []
    assert buffer.feed("50 euros. ") == ["My contact is alex.smith@example.com and my budget is 10.50 euros."]
    assert buffer.feed("Dr. Smith will call.") == []
    assert buffer.feed("", final=True) == ["Dr. Smith will call."]


@pytest.mark.asyncio
async def test_sdk_stream_executes_tools_and_emits_final_text_once(setup):
    calls = []
    async def info(topic):
        calls.append(topic)
        return {"known": True, "information": "Open weekdays"}
    async def callback(*args):
        raise AssertionError("Unexpected write tool")
    driver = Conversation(setup.settings, model=TestModel(call_tools=["get_business_info"], custom_output_text="We are open weekdays."))
    text = "".join([part async for part in driver.run_conversation("Opening hours?", {}, ConversationDeps(info, callback), CancellationToken(), RunUsage())])
    assert text == "We are open weekdays."
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_uncancellable_old_tts_result_never_reaches_audio_queue(setup):
    started, released = asyncio.Event(), asyncio.Event()
    async def stubborn_tts(text, job):
        started.set()
        try:
            await released.wait()
        except asyncio.CancelledError:
            await released.wait()  # Models may finish after cancellation.
        return Waveform(bytes(960), 24000, 1)
    setup.speech.synthesize = stubborn_tts
    await setup.session.start_turn(text="Hello")
    old_task = setup.session.turn_task
    await asyncio.wait_for(started.wait(), 1)
    old_generation = setup.session.generation
    await setup.session.interrupt("test")
    released.set()
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(old_task, 1)
    assert setup.session.generation > old_generation
    assert setup.session.audio_queue.empty()
    assert not any(e["event_type"] == "assistant.phrase.ready" for e in setup.store.events_since(setup.session.id))
    assert setup.session.metrics["cancelled_usage_may_be_incomplete"] is True


@pytest.mark.asyncio
async def test_interruption_flushes_enqueued_packets_and_ignores_late_ack(setup):
    await setup.session.start_turn(text="Hello")
    await finish_turn(setup.session)
    old_generation = setup.session.generation
    assert not setup.session.audio_queue.empty()
    await setup.session.interrupt()
    await setup.session.playback_progress({"generation_id": old_generation, "phrase_id": 1, "samples_played": 480, "completed": True})
    assert setup.session.audio_queue.empty()
    assert setup.session.phrases[(old_generation, 1)].status == "interrupted"
    assert old_generation not in setup.session.completed_generations


@pytest.mark.asyncio
async def test_cancelled_queue_put_cannot_enqueue_a_late_phrase(setup):
    queue = asyncio.Queue(maxsize=1)
    await queue.put("already queued")
    consumer = asyncio.create_task(asyncio.Event().wait())
    task = asyncio.create_task(setup.session._put_phrase(queue, "stale", consumer))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert await queue.get() == "already queued"
    await asyncio.sleep(0)
    assert queue.empty()
    consumer.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await consumer


@pytest.mark.asyncio
async def test_stale_tool_closure_cannot_stage_or_commit_after_new_generation(setup):
    session = setup.session
    session.turn, session.generation = 1, 1
    token = CancellationToken()
    deps = session._bound_deps(1, 1, token)
    await session.interrupt()
    with pytest.raises(asyncio.CancelledError):
        await deps.callback("Alex", "alex@example.com", "Website redesign")
    with pytest.raises(asyncio.CancelledError):
        await deps.business_info("hours")
    assert not setup.store.tool_runs(session.id)
    assert session.pending_callback is None


@pytest.mark.asyncio
async def test_confirmation_requires_exact_completed_readback_and_actual_affirmation(setup):
    session = setup.session
    session.turn, session.generation = 1, 1
    await session.callback("Alex", "alex@example.com", "Website redesign")
    # Another fully heard sentence is not proof that the details were read back.
    session.phrases[(1, 1)] = Phrase(1, 1, 1, "I can help.", 24000, 480, sent_samples=480)
    session.finished_generations.add(1)
    await session.playback_progress({"generation_id": 1, "phrase_id": 1, "samples_played": 480, "completed": True})
    assert not session.context("yes")["callback_confirmation_authorized"]
    await mark_readback_heard(session)
    assert not session.context("yes but change the email")["callback_confirmation_authorized"]
    assert session.context("Yes, please!")["callback_confirmation_authorized"] is True
    assert session.context("Yes please!")["callback_confirmation_authorized"] is True


@pytest.mark.asyncio
async def test_confirmed_callback_survives_interrupted_spoken_confirmation(setup):
    session = setup.session
    session.turn, session.generation = 1, 1
    await session.callback("Alex", "alex@example.com", "Website redesign")
    await mark_readback_heard(session)
    await session.start_turn(text="yes")
    await finish_turn(session)
    callbacks = [r for r in setup.store.tool_runs(session.id) if r["name"] == "create_callback_request"]
    assert len(callbacks) == 1 and callbacks[0]["status"] == "succeeded"
    await session.interrupt("caller_correction")
    saved_callbacks = [r for r in setup.store.tool_runs(session.id) if r["name"] == "create_callback_request"]
    assert len(saved_callbacks) == 1 and saved_callbacks[0]["result"]["status"] == "saved"
    assert len(session.context("What was the result?")["completed_tool_facts"]) == 1


@pytest.mark.asyncio
async def test_changed_details_in_same_model_run_cannot_reuse_earlier_confirmation(setup):
    session = setup.session
    session.turn, session.generation = 1, 1
    await session.callback("Alex", "alex@example.com", "Website redesign")
    await mark_readback_heard(session)
    session.context("yes")
    assert session.confirmation_authorized
    await session.callback("Alex", "new@example.com", "Website redesign")
    result = await session.callback("Alex", "new@example.com", "Website redesign")
    assert result["status"] == "awaiting_confirmation"
    assert not setup.store.tool_runs(session.id)


@pytest.mark.asyncio
async def test_last_playback_ack_after_production_marks_completed_once(setup):
    session = setup.session
    await session.start_turn(text="Hello")
    await finish_turn(session)
    generation = session.generation
    phrase = session.phrases[(generation, 1)]
    phrase.sent_samples = phrase.total_samples
    data = {"generation_id": generation, "phrase_id": 1, "samples_played": phrase.total_samples, "completed": True}
    await session.playback_progress(data)
    await session.playback_progress(data)
    assert generation in session.completed_generations
    assert session.state == "listening"
    assert len([e for e in setup.store.events_since(session.id) if e["event_type"] == "playback.progress"]) == 1


@pytest.mark.asyncio
async def test_decisions_keep_only_latest_waiting_input_and_do_not_block_answer(setup):
    first_started, first_release = asyncio.Event(), asyncio.Event()
    calls = []
    async def decide(pcm, rate, turn, context):
        calls.append(turn)
        if turn == 1:
            first_started.set()
            await first_release.wait()
        return await FakeDecisions().decide_audio(pcm, rate, turn, context)
    setup.decisions.decide_audio = decide
    session = setup.session
    session.queue_decision(b"a", 1)
    await first_started.wait()
    session.queue_decision(b"b", 2)
    session.queue_decision(b"c", 3)
    await session.start_turn(text="Hello")
    await finish_turn(session)
    assert session.phrases and calls == [1]
    first_release.set()
    await asyncio.wait_for(session.decision_task, 1)
    assert calls == [1, 3]
    decisions = [e for e in setup.store.events_since(session.id) if e["event_type"] == "decision.updated"]
    assert [e["turn_id"] for e in decisions] == [1, 3]


@pytest.mark.asyncio
async def test_missing_decision_is_not_zero_frustration_and_no_stale_laughter(setup):
    async def fail(*args):
        raise TimeoutError()
    setup.decisions.decide_audio = fail
    session = setup.session
    session.queue_decision(b"a", 1)
    await session.decision_task
    assert session.latest_decision["status"] == "unavailable"
    assert session.latest_decision["frustration_score"] is None
    setup.settings.decision_adaptation = True
    session.latest_decision.update(status="available", source_turn=1, style="acknowledge_and_simplify", playful_allowed=True)
    session.turn = 2
    policy = session.context("Hello")["response_policy"]
    assert policy["style"] == "acknowledge_and_simplify"
    assert not policy["playful_allowed"]


@pytest.mark.asyncio
async def test_repeated_summary_requests_share_one_model_invocation(setup):
    await setup.session.stop()
    results = await asyncio.gather(*[setup.manager.summary(setup.session.id) for _ in range(5)])
    assert all(result == results[0] for result in results)
    assert setup.conversation.summary_calls == 1
    assert await setup.manager.summary(setup.session.id) == results[0]
    assert setup.conversation.summary_calls == 1


@pytest.mark.asyncio
async def test_failed_summary_usage_is_accounted_and_session_budget_is_enforced(setup):
    await setup.session.stop()
    async def failing(evidence, usage):
        usage.input_tokens += 1000
        raise RuntimeError("provider failed")
    setup.conversation.summarize = failing
    with pytest.raises(RuntimeError):
        await setup.manager.summary(setup.session.id)
    assert setup.session.metrics["input_tokens"] == 1000
    assert setup.session.metrics["summary_usage_may_be_incomplete"]
    setup.settings.max_session_cost_usd = 0.01
    with pytest.raises(BudgetError):
        await setup.manager.summary(setup.session.id)


@pytest.mark.asyncio
async def test_summary_after_restart_still_records_provider_usage(setup):
    await setup.session.stop()
    setup.manager.sessions.pop(setup.session.id)
    await setup.manager.summary(setup.session.id)
    assert setup.store.get_session(setup.session.id)["total_cost_usd"] > 0
    events = setup.store.events_since(setup.session.id)
    assert events[-1]["event_type"] == "metrics.updated"
    assert events[-1]["data"]["input_tokens"] == 100


@pytest.mark.asyncio
async def test_gpu_allocation_stops_at_session_end_and_cost_gate_blocks_new_turn(setup):
    session = setup.session
    setup.settings.gpu_hourly_usd = 1
    session.started -= 3600
    setup.settings.max_session_cost_usd = 0.5
    with pytest.raises(BudgetError):
        await session.start_turn(text="Hello")
    assert session.turn_task is None
    await session.stop()
    before = session.metrics["gpu_cost_usd"]
    await asyncio.sleep(0.01)
    session.update_cost()
    assert session.metrics["gpu_cost_usd"] == before


@pytest.mark.asyncio
async def test_demo_readback_is_displayed_not_audible_but_can_confirm_sample(setup):
    session = setup.session
    session.mode = "demo"
    await session.start_turn(text="Alex; alex@example.com; Website redesign")
    await asyncio.wait_for(session.turn_task, 3)
    await asyncio.sleep(0)
    assert session.pending_callback["readback_complete"]
    assert all(p.status == "displayed" for p in session.phrases.values())
    assert session.context("yes")["heard_history"] == [{"role": "caller", "text": "Alex; alex@example.com; Website redesign"}]
    assert session.confirmation_authorized


@pytest.mark.asyncio
async def test_sdk_replaces_model_success_claim_with_exact_callback_readback(setup):
    async def info(topic):
        return {}
    async def callback(*args):
        return {"status": "awaiting_confirmation", "confirmation_text": "Please confirm these exact details before I save anything."}
    driver = Conversation(setup.settings, model=TestModel(call_tools=["create_callback_request"], custom_output_text="I saved it already!"))
    text = "".join([part async for part in driver.run_conversation("Callback", {}, ConversationDeps(info, callback), CancellationToken(), RunUsage())])
    assert text == "Please confirm these exact details before I save anything."


@pytest.mark.asyncio
async def test_early_playback_ack_waits_for_turn_production_to_finish(setup):
    release = asyncio.Event()
    async def stream(text, context, deps, cancellation, usage):
        yield "A complete phrase. "
        await release.wait()
    setup.conversation.run_conversation = stream
    session = setup.session
    await session.start_turn(text="Hello")
    for _ in range(100):
        if session.phrases:
            break
        await asyncio.sleep(0.001)
    phrase = session.phrases[(session.generation, 1)]
    phrase.sent_samples = phrase.total_samples
    await session.playback_progress({"generation_id": session.generation, "phrase_id": 1, "samples_played": phrase.total_samples, "completed": True})
    assert session.generation not in session.completed_generations
    release.set()
    await finish_turn(session)
    assert session.generation in session.completed_generations
    assert session.state == "listening"


@pytest.mark.asyncio
async def test_close_cancels_pending_decision_and_summary_tasks(setup):
    decision_started, summary_started = asyncio.Event(), asyncio.Event()
    async def decide(*args):
        decision_started.set()
        await asyncio.Event().wait()
    async def summary(*args):
        summary_started.set()
        await asyncio.Event().wait()
    setup.decisions.decide_audio = decide
    setup.session.queue_decision(b"a", 1)
    await decision_started.wait()
    decision_task = setup.session.decision_task
    await setup.session.stop()
    setup.conversation.summarize = summary
    caller = asyncio.create_task(setup.manager.summary(setup.session.id))
    await summary_started.wait()
    await asyncio.wait_for(setup.manager.close(), 1)
    with contextlib.suppress(asyncio.CancelledError):
        await caller
    assert decision_task.done()
    assert not setup.manager.summary_tasks
    assert setup.speech.closed


@pytest.mark.asyncio
async def test_phone_cost_is_unknown_until_started_then_rounded_and_frozen(setup):
    session = setup.session
    session.transport = "phone"
    session.update_cost()
    assert session.metrics["phone_cost_known"] is False
    # Settings' telephony deployment fields are added by the route owner.
    object.__setattr__(setup.settings, "phone_minute_usd", 0.05)
    session.phone_started = session.started - 61
    session.update_cost()
    assert session.metrics["phone_cost_known"] is True
    assert session.metrics["phone_cost_usd"] == 0.10
    await session.stop()
    before = session.metrics["phone_cost_usd"]
    session.update_cost()
    assert session.metrics["phone_cost_usd"] == before


@pytest.mark.asyncio
async def test_playback_stats_ignore_stale_or_regressing_reports_and_never_certify_heard(setup):
    session = setup.session
    phrase = Phrase(1, session.generation, 1, "Confirm these details.", 24000, 480)
    session.phrases[(session.generation, 1)] = phrase
    report = {"generation_id": session.generation, "underrun_events": 2,
              "underrun_frames": 480, "sample_rate": 48000}
    session.playback_stats(report)
    assert session.metrics["playback_underrun_ms"] == 10
    assert phrase.status != "heard" and not session.completed_generations
    session.playback_stats({**report, "generation_id": session.generation + 1, "underrun_frames": 960})
    session.playback_stats({**report, "underrun_events": 1, "underrun_frames": 960})
    session.playback_stats({**report, "underrun_frames": 240})
    assert session.metrics["playback_underrun_events"] == 2
    assert session.metrics["playback_underrun_frames"] == 480
    session.generation += 1
    session.playback_stats({**report, "generation_id": session.generation,
                            "underrun_events": 0, "underrun_frames": 0})
    assert session.metrics["playback_underrun_events"] == 0


@pytest.mark.asyncio
async def test_native_transport_warmup_does_not_block_session_and_is_cancelled_on_stop(setup):
    await setup.session.stop('replace_fixture')
    setup.settings.speech_provider = 'qwen'
    started, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def warm():
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return {'status': 'transport_response', 'http_status': 400}
    setup.decisions.warm_transport = warm
    session = await asyncio.wait_for(setup.manager.create(), .5)
    await asyncio.wait_for(started.wait(), .5)
    assert not session.ended and not release.is_set()
    await session.stop('test_complete')
    assert cancelled.is_set()
