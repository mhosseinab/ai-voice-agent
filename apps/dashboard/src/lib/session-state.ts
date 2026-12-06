import type { Decision, Metrics, Summary, ToolRun, Turn, VoiceEvent } from './types';

export interface ConversationState { turns: Turn[]; tools: ToolRun[]; decision: Decision | null; metrics: Metrics; summary: Summary | null; filler: string | null; lastSeq: number; eventCount: number }
export const emptyState = (): ConversationState => ({ turns: [], tools: [], decision: null, metrics: {}, summary: null, filler: null, lastSeq: 0, eventCount: 0 });

export function reduceEvent(state: ConversationState, event: VoiceEvent): ConversationState {
  if (event.protocol_version !== 1 || event.event_seq <= state.lastSeq) return state;
  const d = event.data;
  let next = { ...state, lastSeq: event.event_seq, eventCount: state.eventCount + 1 };
  const turn = event.turn_id ?? 0, generation = event.generation_id ?? 0;
  const assistantId = `a-${turn}-${generation}`;
  const ensureAssistant = () => {
    if (!next.turns.some(t => t.id === assistantId)) next.turns = [...next.turns, { id: assistantId, turn_id: turn, generation_id: generation, role: 'assistant', text: '', timestamp: event.timestamp, phrases: [], simulated: d.simulated === true }];
    else if (d.simulated === true) next.turns = next.turns.map(t => t.id === assistantId ? { ...t, simulated: true } : t);
  };
  if (event.event_type === 'speech.backchannel') next.turns = [...next.turns, { id: `b-${event.event_seq}`, turn_id: turn, role: 'user', text: String(d.text ?? ''), timestamp: event.timestamp, phrases: [], backchannel: true }];
  if (event.event_type === 'live.caption') {
    const id = `live-${String(d.caption_id)}`;
    const existing = next.turns.find(t => t.id === id);
    next.turns = existing ? next.turns.map(t => t.id === id ? { ...t, text: t.text + String(d.delta ?? '') } : t)
      : [...next.turns, { id, turn_id: turn, role: d.role === 'user' ? 'user' : 'assistant', text: String(d.delta ?? ''), timestamp: event.timestamp, phrases: [], caption: true }];
  }
  if (event.event_type === 'filler.started') next.filler = String(d.text ?? '');
  if (['filler.completed', 'filler.cancelled', 'playback.clear', 'session.ended'].includes(event.event_type)) next.filler = null;
  if (event.event_type === 'transcript.final') next.turns = [...next.turns, { id: `u-${turn}-${event.event_seq}`, turn_id: turn, role: 'user', text: String(d.text ?? ''), timestamp: event.timestamp, phrases: [], simulated: d.simulated === true }];
  if (event.event_type === 'assistant.text.delta') {
    ensureAssistant(); next.turns = next.turns.map(t => t.id === assistantId ? { ...t, text: t.text + String(d.text ?? '') } : t);
  }
  if (event.event_type === 'assistant.phrase.ready') {
    ensureAssistant();
    next.turns = next.turns.map(t => t.id !== assistantId ? t : { ...t, phrases: [...t.phrases.filter(p => p.phrase_id !== Number(d.phrase_id)), { phrase_id: Number(d.phrase_id), text: String(d.text ?? ''), total_samples: d.total_samples === null ? null : Number(d.total_samples ?? 0), samples_played: 0, status: 'generated' }] });
  }
  if (event.event_type === 'assistant.phrase.completed') {
    next.turns = next.turns.map(t => t.id !== assistantId ? t : { ...t, phrases: t.phrases.map(p => p.phrase_id !== Number(d.phrase_id) ? p : { ...p, total_samples: Number(d.total_samples) }) });
  }
  if (event.event_type === 'playback.progress') {
    const gen = Number(d.generation_id ?? generation);
    next.turns = next.turns.map(t => t.simulated || t.generation_id !== gen ? t : { ...t, phrases: t.phrases.map(p => p.phrase_id !== Number(d.phrase_id) || p.status === 'interrupted' ? p : { ...p, samples_played: Math.max(p.samples_played, Number(d.samples_played ?? 0)), status: d.completed ? 'heard' : 'playing' }) });
  }
  if (event.event_type === 'playback.clear') {
    const gen = Number(d.generation_id ?? generation);
    next.turns = next.turns.map(t => t.simulated || t.role !== 'assistant' || (t.generation_id ?? 0) >= gen ? t : { ...t, interrupted: t.phrases.some(p => p.status !== 'heard') || !t.phrases.length, phrases: t.phrases.map(p => p.status === 'heard' ? p : { ...p, status: 'interrupted' }) });
  }
  if (event.event_type === 'decision.updated') {
    const result = { ...d, received_at: Date.now() } as unknown as Decision;
    if (!state.decision || result.source_turn >= state.decision.source_turn) next.decision = result;
  }
  if (event.event_type === 'tool.started' || event.event_type === 'tool.finished') {
    const id = String(d.tool_run_id ?? event.event_seq), old = next.tools.find(t => t.id === id);
    const item: ToolRun = { id, name: String(d.name ?? old?.name ?? 'Tool'), status: String(d.status ?? (event.event_type === 'tool.started' ? 'running' : d.error ? 'failed' : 'succeeded')), arguments: (d.arguments ?? old?.arguments) as ToolRun['arguments'], result: d.result as ToolRun['result'], error: d.error ? String(d.error) : undefined, timestamp: event.timestamp };
    next.tools = old ? next.tools.map(t => t.id === id ? item : t) : [...next.tools, item];
  }
  if (event.event_type === 'metrics.updated') next.metrics = { ...next.metrics, ...d };
  if (event.event_type === 'summary.ready') next.summary = (d.summary ?? d) as unknown as Summary;
  return next;
}
