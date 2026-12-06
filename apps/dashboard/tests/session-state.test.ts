import { describe, expect, it } from 'vitest';
import { emptyState, reduceEvent } from '../src/lib/session-state';
import type { VoiceEvent } from '../src/lib/types';
const event = (event_seq: number, event_type: string, data: Record<string, unknown>, generation_id = 1): VoiceEvent => ({ protocol_version: 1, session_id: 'test', event_seq, event_type, timestamp: new Date(0).toISOString(), turn_id: 1, generation_id, data });
describe('event projection', () => {
  it('keeps full-duplex captions separate and never creates heard phrases from transcript timing', () => {
    let state = reduceEvent(emptyState(), event(1, 'live.caption', {caption_id:'user-1', role:'user', delta:'What are'}));
    state = reduceEvent(state, event(2, 'live.caption', {caption_id:'assistant-1', role:'assistant', delta:'Sure.'}));
    state = reduceEvent(state, event(3, 'live.caption', {caption_id:'user-1', role:'user', delta:' your hours?'}));
    expect(state.turns).toHaveLength(2);
    expect(state.turns[0].text).toBe('What are your hours?');
    expect(state.turns[1]).toMatchObject({caption:true, phrases:[]});
    expect(state.turns.flatMap(t => t.phrases)).toHaveLength(0);
  });
  it('shows a backchannel without creating an interrupted assistant turn', () => {
    let state = reduceEvent(emptyState(), event(1, 'assistant.phrase.ready', { phrase_id: 1, text: 'Our services include design.', total_samples: 200 }));
    state = reduceEvent(state, event(2, 'speech.backchannel', { text: 'Mm-hmm.', reason: 'short_acknowledgment_during_statement' }));
    expect(state.turns).toHaveLength(2);
    expect(state.turns[1]).toMatchObject({ role: 'user', text: 'Mm-hmm.', backchannel: true });
    expect(state.turns[0].interrupted).not.toBe(true);
  });
  it('keeps filler separate from answer history and clears its status on interruption', () => {
    let state = reduceEvent(emptyState(), event(1, 'filler.started', { phrase_id: 4294967295, text: 'One moment.' }));
    expect(state.turns).toHaveLength(0);
    expect(state.filler).toBe('One moment.');
    state = reduceEvent(state, event(2, 'playback.clear', { generation_id: 2 }, 2));
    expect(state.filler).toBeNull();
  });

  it('keeps streamed sample totals unknown until EOF without treating partial playback as complete', () => {
    let state = reduceEvent(emptyState(), event(1, 'assistant.phrase.ready', { phrase_id: 1, text: 'Hello.', total_samples: null, streaming: true }));
    expect(state.turns[0].phrases[0].total_samples).toBeNull();
    state = reduceEvent(state, event(2, 'playback.progress', { generation_id: 1, phrase_id: 1, samples_played: 100, completed: false }));
    expect(state.turns[0].phrases[0].status).toBe('playing');
    state = reduceEvent(state, event(3, 'assistant.phrase.completed', { phrase_id: 1, total_samples: 200 }));
    expect(state.turns[0].phrases[0].status).toBe('playing');
    expect(state.turns[0].phrases[0].total_samples).toBe(200);
    state = reduceEvent(state, event(4, 'playback.progress', { generation_id: 1, phrase_id: 1, samples_played: 200, completed: true }));
    expect(state.turns[0].phrases[0].status).toBe('heard');
  });
  it('does not duplicate replayed transcript or tool state', () => {
    const e = event(1, 'transcript.final', { text: 'Hello' }); const state = reduceEvent(emptyState(), e);
    expect(reduceEvent(state, e)).toBe(state); expect(state.turns).toHaveLength(1);
  });
  it('preserves heard phrases and marks the rest interrupted', () => {
    let state = emptyState();
    state = reduceEvent(state, event(1, 'assistant.phrase.ready', { phrase_id: 1, text: 'Already heard.', total_samples: 100 }));
    state = reduceEvent(state, event(2, 'assistant.phrase.ready', { phrase_id: 2, text: 'Still speaking.', total_samples: 100 }));
    state = reduceEvent(state, event(3, 'playback.progress', { generation_id: 1, phrase_id: 1, samples_played: 100, completed: true }));
    state = reduceEvent(state, event(4, 'playback.clear', { generation_id: 2 }, 2));
    expect(state.turns[0].phrases.map(p => p.status)).toEqual(['heard', 'interrupted']);
  });
  it('does not overwrite the current decision with a late older turn', () => {
    let state = reduceEvent(emptyState(), event(1, 'decision.updated', { source_turn: 2, status: 'available' }));
    state = reduceEvent(state, event(2, 'decision.updated', { source_turn: 1, status: 'available' }));
    expect(state.decision?.source_turn).toBe(2);
  });
  it('keeps sample output distinct from interrupted or played speech when the session ends', () => {
    let state = emptyState();
    state = reduceEvent(state, event(1, 'assistant.text.delta', { text: 'Sample answer.', simulated: true }));
    state = reduceEvent(state, event(2, 'assistant.phrase.ready', { phrase_id: 1, text: 'Sample answer.', total_samples: 0, simulated: true }));
    state = reduceEvent(state, event(3, 'playback.clear', { generation_id: 2, reason: 'session_ended' }, 2));
    state = reduceEvent(state, event(4, 'session.ended', { reason: 'operator_stop' }, 2));
    expect(state.turns[0].simulated).toBe(true);
    expect(state.turns[0].interrupted).not.toBe(true);
    expect(state.turns[0].phrases[0].status).toBe('generated');
    state = reduceEvent(state, event(5, 'playback.progress', { generation_id: 1, phrase_id: 1, samples_played: 0, completed: true }));
    expect(state.turns[0].phrases[0].status).toBe('generated');
  });
  it('still marks live generated text with no audible phrase as interrupted', () => {
    let state = reduceEvent(emptyState(), event(1, 'assistant.text.delta', { text: 'Unplayed live answer.', simulated: false }));
    state = reduceEvent(state, event(2, 'playback.clear', { generation_id: 2 }, 2));
    expect(state.turns[0].interrupted).toBe(true);
  });
});
