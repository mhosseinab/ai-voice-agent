import { useCallback, useEffect, useRef, useState } from 'react';
import { VoiceAudio } from '../lib/audio';
import { LiveVoice } from '../lib/live-audio';
import { emptyState, reduceEvent } from '../lib/session-state';
import type { Health, Session, SessionStatus, Summary, VoiceEvent } from '../lib/types';

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, { method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', headers: body === undefined ? undefined : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
  const value = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = value.detail ?? value.message;
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map(item => item.msg).filter(Boolean).join(' · ')
      : detail?.message ?? `Request failed (${response.status}).`);
  }
  return value as T;
}

export function useSession() {
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  const sessionRef = useRef<Session | null>(null);
  const [status, setStatus] = useState<SessionStatus>('idle');
  const statusRef = useRef<SessionStatus>('idle');
  const [connected, setConnected] = useState(false);
  const [muted, setMuted] = useState(false);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [summaryBusy, setSummaryBusy] = useState(false);
  const [state, setState] = useState(emptyState);
  const stateRef = useRef(state);
  const [elapsed, setElapsed] = useState(0);
  const started = useRef(0);
  const sockets = useRef<{ events?: WebSocket; audio?: WebSocket }>({});
  const audio = useRef<VoiceAudio | null>(null);
  const liveAudio = useRef<LiveVoice | null>(null);
  const [voiceProvider, setVoiceProvider] = useState(() => localStorage.getItem('cadence.voiceProvider') ?? '');
  const [voiceModel, setVoiceModel] = useState(() => localStorage.getItem('cadence.voiceModel') ?? '');
  const outputDevice = useRef('');
  const closing = useRef(false);
  const generation = useRef(0);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectCount = useRef(0);
  const networkPaused = useRef(false);
  const connectRef = useRef<(s: Session, resume: boolean) => Promise<void>>(async () => {});

  const setSessionStatus = useCallback((next: SessionStatus) => { statusRef.current = next; setStatus(next); }, []);
  const send = useCallback((event_type: string, data: Record<string, unknown> = {}) => {
    const socket = sockets.current.events;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ event_type, data }));
  }, []);
  const ensureAudio = useCallback(() => {
    audio.current ??= new VoiceAudio(send, setLevel, setError, outputDevice.current);
    return audio.current;
  }, [send]);

  const refreshHealth = useCallback(async () => {
    try {
      // Readiness may legitimately use HTTP 503 while the speech worker warms up.
      const response = await fetch('/health/ready', { credentials: 'same-origin' });
      const data = await response.json();
      if (!data || typeof data !== 'object' || !('mode' in data || 'ready' in data)) throw new Error('Invalid readiness response');
      setHealth(data); setHealthError(false);
    } catch { setHealthError(true); }
  }, []);

  const closeSockets = useCallback(() => {
    closing.current = true;
    if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
    reconnectTimer.current = null;
    if (sockets.current.events) { sockets.current.events.onclose = null; sockets.current.events.close(); }
    if (sockets.current.audio) { sockets.current.audio.onclose = null; sockets.current.audio.close(); }
    sockets.current = {};
    setConnected(false);
  }, []);

  const handleEvent = useCallback((event: VoiceEvent) => {
    if (event.session_id !== sessionRef.current?.session_id || event.protocol_version !== 1 || event.event_seq <= stateRef.current.lastSeq) return;
    stateRef.current = reduceEvent(stateRef.current, event); setState(stateRef.current);
    const d = event.data;
    if (event.event_type === 'live.output.blocked') { liveAudio.current?.block(true); send('live.output.blocked.ack', { token: d.token }); }
    if (event.event_type === 'live.output.unblocked') liveAudio.current?.block(false);
    if (event.event_type === 'live.disconnected') { liveAudio.current?.pause(); networkPaused.current = true; setSessionStatus('paused'); }
    if (event.generation_id != null) generation.current = Math.max(generation.current, event.generation_id);
    if (event.event_type === 'playback.clear') {
      generation.current = Math.max(generation.current, Number(d.generation_id ?? event.generation_id ?? 0));
      audio.current?.clear(generation.current);
    }
    if (event.event_type === 'session.state' || event.event_type === 'session.ready') {
      const next = String(d.status ?? 'listening') as SessionStatus;
      setSessionStatus(networkPaused.current && next !== 'ended' ? 'paused' : next);
      if (typeof d.muted === 'boolean') setMuted(d.muted);
    }
    if (event.event_type === 'error') setError(String(d.message ?? 'The session reported an error.'));
    if (event.event_type === 'session.ended') {
      setSessionStatus('ended'); closeSockets(); liveAudio.current?.pause(); liveAudio.current = null; void audio.current?.close(); audio.current = null;
    }
  }, [closeSockets, send, setSessionStatus]);

  const onDisconnect = useCallback(() => {
    if (closing.current || statusRef.current === 'ended' || !sessionRef.current) return;
    setConnected(false); networkPaused.current = true; setSessionStatus('paused');
    liveAudio.current?.pause();
    audio.current?.pause(); audio.current?.clear(generation.current + 1);
    sockets.current.audio?.close(); sockets.current.audio = undefined;
    if (reconnectTimer.current) return;
    reconnectTimer.current = setTimeout(async () => {
      reconnectTimer.current = null;
      if (closing.current || !sessionRef.current) return;
      try {
        const renewed = await api<{ credential: string }>(`/sessions/${sessionRef.current.session_id}/credential`, {});
        const updated = { ...sessionRef.current, credential: renewed.credential };
        sessionRef.current = updated; setSession(updated);
        await connectRef.current(updated, false);
        setError('Connection restored. Resume explicitly when you are ready.');
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Unable to reconnect.');
        reconnectCount.current++;
        if (reconnectCount.current < 5) onDisconnect();
      }
    }, Math.min(1000 * 2 ** reconnectCount.current, 12000));
  }, [setSessionStatus]);

  const connect = useCallback(async (s: Session, withAudio: boolean) => {
    const base = `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}`;
    const open = (path: string, kind: 'events' | 'audio') => new Promise<void>((resolve, reject) => {
      const previous = sockets.current[kind];
      if (previous?.readyState === WebSocket.OPEN) { if (kind === 'events') setConnected(true); return resolve(); }
      if (previous) { previous.onclose = null; previous.close(); }
      const socket = new WebSocket(`${base}${path}`, ['cadence.v1', `credential.${s.credential}`]);
      sockets.current[kind] = socket;
      socket.binaryType = 'arraybuffer';
      const timer = setTimeout(() => { socket.close(); reject(new Error('The session connection timed out.')); }, 10000);
      socket.onopen = () => {
        clearTimeout(timer);
        if (kind === 'audio') ensureAudio().attach(socket);
        if (kind === 'events') { setConnected(true); reconnectCount.current = 0; }
        resolve();
      };
      socket.onerror = () => { clearTimeout(timer); reject(new Error('Unable to open the session connection. Check the server and allowed origins.')); };
      socket.onclose = () => { clearTimeout(timer); if (sockets.current[kind] === socket) onDisconnect(); };
      socket.onmessage = ({ data }) => {
        if (kind === 'audio' && data instanceof ArrayBuffer) audio.current?.receive(data);
        if (kind === 'events' && typeof data === 'string') {
          try { handleEvent(JSON.parse(data)); } catch { setError('An invalid session event was ignored.'); }
        }
      };
    });
    await open(`/ws/sessions/${s.session_id}/events?after=${stateRef.current.lastSeq}`, 'events');
    if (withAudio && s.mode === 'live' && s.transport !== 'phone') await open(`/ws/sessions/${s.session_id}/audio`, 'audio');
  }, [ensureAudio, handleEvent, onDisconnect]);
  connectRef.current = connect;

  const login = useCallback(async (token: string) => { await api('/auth/login', { token }); setError(null); }, []);
  const testSpeaker = useCallback(async () => { await ensureAudio().testOutput(); }, [ensureAudio]);
  const selectSpeaker = useCallback(async (id: string) => {
    await ensureAudio().setOutputDevice(id); await liveAudio.current?.setOutputDevice(id); outputDevice.current = id;
  }, [ensureAudio]);
  const startLive = useCallback(async (s: Session) => {
    liveAudio.current?.pause();
    const live = liveAudio.current = new LiveVoice(sdp => api<{sdp: string}>(`/sessions/${s.session_id}/live`, { sdp }), setError, onDisconnect, outputDevice.current, setLevel);
    await live.start();
  }, [onDisconnect]);
  const start = useCallback(async (configuration: 'live' | 'draft' = 'live', language?: 'fa' | 'en') => {
    setBusy(true); setError(null); setSessionStatus('connecting');
    const mode = health?.mode ?? 'demo';
    try {
      if (mode === 'live') await ensureAudio().prepare();
      if (mode === 'demo') await api('/auth/demo', {}).catch(() => undefined); // existing operator cookie also works
      const selected = voiceProvider || health?.default_voice_provider || 'pipeline';
      const profile = health?.voice_profiles?.find(p => p.id === selected);
      const s = await api<Session>('/sessions', { transport: 'browser', mode, configuration, ...(language ? { language } : {}), ...(mode === 'live' ? { voice_provider: selected, ...(selected === 'gpt_live' ? {voice_model: voiceModel || profile?.default_model || 'gpt-live-1.1'} : {}) } : {}) });
      closing.current = false; networkPaused.current = false; generation.current = 0; reconnectCount.current = 0;
      stateRef.current = emptyState(); setState(stateRef.current);
      sessionRef.current = s; setSession(s); setMuted(false); started.current = Date.now(); setElapsed(0);
      await connect(s, true);
      if (mode === 'live') {
        try { send('control.resume'); if (s.config.voice_provider === 'gpt_live') await startLive(s); else await ensureAudio().startCapture(); }
        catch (e) { setError(e instanceof Error ? e.message : 'Microphone access failed.'); networkPaused.current = true; setSessionStatus('paused'); await api(`/sessions/${s.session_id}/stop`, {}).catch(() => undefined); liveAudio.current?.pause(); return; }
      }
      setSessionStatus('listening');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to start a session.');
      if (sessionRef.current && !closing.current) { setSessionStatus('paused'); networkPaused.current = true; }
      else setSessionStatus('idle');
    } finally { setBusy(false); }
  }, [connect, ensureAudio, health, send, setSessionStatus, voiceProvider, voiceModel, startLive]);

  const stop = useCallback(async () => {
    if (!sessionRef.current) return;
    setBusy(true); audio.current?.pause(); audio.current?.clear(generation.current + 1);
    liveAudio.current?.block(true); liveAudio.current?.mute(true);
    try { await api(`/sessions/${sessionRef.current.session_id}/stop`, {}); closeSockets(); setSessionStatus('ended'); await audio.current?.close(); audio.current = null; }
    catch (e) { setError(e instanceof Error ? e.message : 'Unable to stop the session.'); send('control.stop'); }
    finally { setBusy(false); }
  }, [closeSockets, send, setSessionStatus]);

  const interrupt = useCallback(() => {
    // Server owns generation IDs; locally discard the old generation immediately.
    audio.current?.clear(generation.current + 1); liveAudio.current?.pause(); send('control.interrupt');
  }, [send]);

  const toggleMute = useCallback(() => { const next = !muted; setMuted(next); if (sessionRef.current?.config.voice_provider === 'gpt_live') liveAudio.current?.mute(next); else audio.current?.mute(next); send('control.mute', { muted: next }); }, [muted, send]);
  const resume = useCallback(async () => {
    if (!sessionRef.current) return;
    setBusy(true); setError(null);
    try {
      if (sessionRef.current.mode === 'live' && sessionRef.current.transport !== 'phone') await ensureAudio().prepare();
      await connect(sessionRef.current, true);
      send('control.resume'); networkPaused.current = false;
      if (sessionRef.current.mode === 'live' && sessionRef.current.transport !== 'phone') {
        if (sessionRef.current.config.voice_provider === 'gpt_live') await startLive(sessionRef.current);
        else await ensureAudio().startCapture();
      }
      setMuted(false); setSessionStatus('listening');
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to resume.'); }
    finally { setBusy(false); }
  }, [connect, ensureAudio, send, setSessionStatus, startLive]);

  const monitor = useCallback(async (id: string, credential?: string) => {
    setBusy(true); setError(null);
    try {
      const record = await api<Session & { state?: string; generation_id?: number }>(`/sessions/${id}`);
      if (record.transport !== 'phone') throw new Error('Monitoring is available for active phone sessions.');
      if (record.status === 'ended') throw new Error('This phone session has ended. Export its saved evidence from Sessions.');
      const token = credential ?? (await api<{ credential: string }>(`/sessions/${id}/credential`, {})).credential;
      closeSockets(); await audio.current?.close(); audio.current = null;
      const s = { ...record, session_id: id, credential: token, protocol_version: 1, mode: 'live' as const, output_sample_rate: record.output_sample_rate ?? 24000 };
      sessionRef.current = s; setSession(s); stateRef.current = emptyState(); setState(stateRef.current);
      closing.current = false; networkPaused.current = false; generation.current = record.generation_id ?? 0;
      started.current = record.created_at ? Date.parse(record.created_at) : Date.now(); setElapsed(Math.floor((Date.now() - started.current) / 1000));
      await connect(s, false); setSessionStatus((record.state ?? 'listening') as SessionStatus); setMuted(false);
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to monitor the phone session.'); }
    finally { setBusy(false); }
  }, [closeSockets, connect, setSessionStatus]);

  const summarize = useCallback(async () => {
    if (!sessionRef.current) return;
    setSummaryBusy(true); setError(null);
    try {
      const result = await api<{ summary?: Summary } & Partial<Summary>>(`/sessions/${sessionRef.current.session_id}/summary`, {});
      const summary = result.summary ?? result as Summary;
      stateRef.current = { ...stateRef.current, summary }; setState(stateRef.current);
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to create a summary.'); }
    finally { setSummaryBusy(false); }
  }, []);

  const exportSession = useCallback(async (id?: string) => {
    const selected = id ?? sessionRef.current?.session_id;
    if (!selected) return;
    try {
      const data = await api(`/sessions/${selected}/export`);
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = `cadence-${selected.slice(0, 12)}.json`; anchor.click(); URL.revokeObjectURL(url);
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to export.'); }
  }, []);

  useEffect(() => { void refreshHealth(); const timer = setInterval(refreshHealth, 15000); return () => clearInterval(timer); }, [refreshHealth]);
  useEffect(() => { const timer = setInterval(() => { if (started.current && statusRef.current !== 'ended') setElapsed(Math.floor((Date.now() - started.current) / 1000)); }, 1000); return () => clearInterval(timer); }, []);
  useEffect(() => () => { closing.current = true; liveAudio.current?.pause(); if (reconnectTimer.current) clearTimeout(reconnectTimer.current); sockets.current.events?.close(); sockets.current.audio?.close(); void audio.current?.close(); }, []);

  const selectedProvider = voiceProvider || health?.default_voice_provider || 'pipeline';
  const profile = health?.voice_profiles?.find(p => p.id === selectedProvider);
  return { health, healthError, refreshHealth, voiceProvider: selectedProvider, voiceModel: voiceModel || profile?.default_model || '', selectVoiceProvider: (value: string) => { setVoiceProvider(value); setVoiceModel(''); localStorage.setItem('cadence.voiceProvider', value); localStorage.removeItem('cadence.voiceModel'); }, setVoiceModel: (value: string) => { setVoiceModel(value); localStorage.setItem('cadence.voiceModel', value); }, ready: profile?.ready ?? health?.ready, profile, session, status, connected, muted, level, error, dismissError: () => setError(null), busy, summaryBusy, elapsed, ...state, start, stop, interrupt, toggleMute, resume, monitor, login, summarize, exportSession, testSpeaker, selectSpeaker, sendDemo: (text: string) => send('demo.message', { text }) };
}
