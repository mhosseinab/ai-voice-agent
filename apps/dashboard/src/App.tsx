import { useEffect, useRef, useState } from 'react';
import { Activity, ArrowDownToLine, ArrowRight, AudioLines, BookOpen, Check, CheckCheck, ChevronDown, ChevronRight, CircleHelp, Clock3, Code2, Headphones, History, Info, LoaderCircle, LockKeyhole, Mic, MicOff, MoreHorizontal, Phone, Play, Radio, RefreshCw, ShieldCheck, SlidersHorizontal, Sparkles, Square, Volume2, Waves, WifiOff, Wrench, X, Zap } from 'lucide-react';
import { Button } from './components/ui/button';
import { PhonePanel } from './components/phone-panel';
import { AgentSettings } from './components/agent-settings';
import { api, useSession } from './hooks/use-session';
import { cn, duration, milliseconds, money, readable } from './lib/utils';
import type { Health, Summary, Turn } from './lib/types';

type Panel = 'workspace' | 'sessions' | 'setup' | 'phone';

function Brand({ small = false }: { small?: boolean }) {
  return <div className={cn('brand-mark', small && 'small')} aria-hidden="true"><span /><span /><span /><span /></div>;
}

function Signal({ level, active, sample }: { level: number; active: boolean; sample: boolean }) {
  return <div className={cn('signal', active && 'active', sample && 'sample')} aria-label={sample ? 'Sample visualization, not live audio' : active ? 'Microphone input level' : 'No audio capture'}>
    {Array.from({ length: 73 }, (_, i) => {
      const envelope = Math.sin((i / 72) * Math.PI) ** 1.5;
      const shape = (Math.sin(i * 1.89) + Math.cos(i * 0.61) + 2.3) / 4.3;
      const height = sample ? 6 + envelope * shape * 65 : active ? 4 + envelope * shape * Math.min(level * 700, 72) : 3 + envelope * shape * 18;
      return <span key={i} style={{ height: `${height}px`, animationDelay: `${(i % 11) * -0.13}s` }} />;
    })}
  </div>;
}

function TranscriptTurn({ turn, demo }: { turn: Turn; demo: boolean }) {
  const assistant = turn.role === 'assistant';
  const simulated = turn.simulated ?? demo;
  const allHeard = !simulated && turn.phrases.length > 0 && turn.phrases.every(p => p.status === 'heard');
  const playing = turn.phrases.some(p => p.status === 'playing');
  return <article className={cn('transcript-turn', assistant && 'assistant-turn')}>
    <div className={cn('speaker-icon', assistant ? 'speaker-agent' : 'speaker-user')}>{assistant ? <AudioLines size={17} /> : <Mic size={16} />}</div>
    <div className="turn-body">
      <div className="turn-label"><strong>{assistant ? 'Cadence' : simulated ? 'Sample caller' : 'You'}</strong><span>{new Date(turn.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>{assistant && <span className={cn('utterance-state', !simulated && turn.interrupted && 'interrupted', allHeard && 'heard')}>{turn.caption ? 'Live caption · playback unverified' : simulated ? 'Sample output' : turn.interrupted ? 'Interrupted' : allHeard ? 'Played' : playing ? 'Playing' : 'Generated'}{allHeard && <CheckCheck size={12} />}</span>}</div>
      <p dir="auto">{turn.text || turn.phrases.map(p => p.text).join(' ') || <span className="thinking-dots">Preparing a response<span>···</span></span>}</p>
      {turn.backchannel && <div className="phrase-detail">Acknowledgment · agent kept speaking</div>}
      {!simulated && turn.interrupted && <div className="phrase-detail"><Square size={10} />{turn.phrases.some(p => p.status === 'heard') ? `${turn.phrases.filter(p => p.status === 'heard').length} completed phrase(s) retained in conversation history.` : 'Unplayed text is excluded from the next reply’s history.'}</div>}
    </div>
  </article>;
}

function Modal({ title, subtitle, children, onClose }: { title: string; subtitle?: string; children: React.ReactNode; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog className="modal" ref={ref} onCancel={onClose} onClick={e => { if (e.target === ref.current) onClose(); }}>
    <div className="modal-title"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><Button variant="ghost" size="icon" aria-label="Close dialog" onClick={onClose}><X size={18} /></Button></div>{children}
  </dialog>;
}

function SummaryContent({ summary }: { summary: Summary }) {
  return <div className="summary-content">
    {summary.simulated && <div className="notice compact"><Info size={16} />Deterministic sample summary. Live sessions use PydanticAI.</div>}
    <div><span className="field-label">Customer request</span><p>{summary.customer_request}</p></div>
    <div className="summary-outcome"><CheckCheck size={19} /><div><span className="field-label">Outcome</span><p>{summary.outcome}</p></div></div>
    {([['Actions taken', summary.actions_taken], ['Unresolved items', summary.unresolved_items], ['Next steps', summary.next_steps]] as const).map(([label, items]) => <div key={label}><span className="field-label">{label}</span>{items?.length ? <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul> : <p className="muted">None recorded.</p>}</div>)}
  </div>;
}

function SetupPanel({ health, config, onLogin }: { health: Health | null; config: Record<string, unknown>; onLogin: () => void }) {
  const components = health?.components ?? {};
  const conversation = components.conversation;
  const qwenConversation = typeof conversation === 'object' && conversation !== null && 'provider' in conversation && conversation.provider === 'qwen';
  const liveSetup = config.voice_provider === 'gpt_live' || (typeof components.speech === 'object' && components.speech !== null && 'provider' in components.speech && components.speech.provider === 'gpt_live');
  const conversationDescription = qwenConversation ? 'PydanticAI · Qwen · Frankfurt' : 'PydanticAI · Gemini Flash-Lite';
  const qwenSpeech = typeof components.speech === 'object' && components.speech !== null && 'provider' in components.speech && components.speech.provider === 'qwen';
  return <div className="setup-grid">
    <section className="card setup-card"><div className="card-heading"><div className="heading-icon"><SlidersHorizontal size={18} /></div><h2>Runtime configuration</h2></div><p className="card-description">Selectable voice frontends with shared, verified business tools.</p>
      <div className="pipeline-list">{(liveSetup ? [['01', 'Capture', 'WebRTC microphone and speaker'], ['02', 'Converse', 'GPT-Live · native full-duplex speech'], ['03', 'Delegate', conversationDescription], ['04', 'Verify', 'Exact callback readback · tracked application playback']] : [['01', 'Capture', '16 kHz mono PCM · AudioWorklet'], ['02', 'Transcribe', qwenSpeech ? 'Qwen streaming ASR · Singapore' : 'faster-whisper · large-v3-turbo'], ['03', 'Respond', conversationDescription], ['04', 'Speak', qwenSpeech ? 'Qwen streaming TTS · Singapore' : 'Chatterbox Turbo · English'], ['05', 'Observe', qwenSpeech ? 'Transcript decisions · Singapore' : qwenConversation ? 'Unavailable' : 'Gemini audio decisions · asynchronous']]).map(([n, name, description]) => <div key={n}><span className="pipeline-step">{n}</span><div><strong>{name}</strong><span>{description}</span></div><ChevronRight size={16} /></div>)}</div>
      <div className="notice compact"><Info size={16} />Provider settings are managed on the server. Secrets never enter this dashboard.</div>
    </section>
    <section className="card setup-card"><div className="card-heading"><div className="heading-icon"><ShieldCheck size={18} /></div><h2>Connection & access</h2></div>
      <div className="setup-pair"><span>Runtime mode</span><strong>{health?.mode === 'live' ? 'Live providers' : health?.mode === 'demo' ? 'Local simulation' : 'Not connected'}</strong></div>
      <div className="setup-pair"><span>Transport</span><strong>Authenticated WebSockets</strong></div><div className="setup-pair"><span>Active sessions</span><strong>1 maximum</strong></div><div className="setup-pair"><span>Audio retention</span><strong>Memory only by default</strong></div>
      <Button variant="secondary" onClick={onLogin}><LockKeyhole size={15} />Operator sign in</Button>
      <div className="setup-divider" /><span className="field-label">Provider readiness</span>
      {Object.keys(components).length ? Object.entries(components).map(([key, value]) => <div className="provider-item" key={key}><span>{readable(key)}</span><code>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</code></div>) : <p className="muted">Readiness details will appear when the server is available.</p>}
      {Object.keys(config).length > 0 && <details className="config-details"><summary><Code2 size={15} />Session configuration<ChevronDown size={15} /></summary><pre>{JSON.stringify(config, null, 2)}</pre></details>}
    </section>
  </div>;
}

function SpeakerControls({ test, select, active }: { test: () => Promise<void>; select: (id: string) => Promise<void>; active: boolean }) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [selected, setSelected] = useState('');
  const [message, setMessage] = useState('');
  const [testing, setTesting] = useState(false);
  async function refresh() {
    const all = await navigator.mediaDevices.enumerateDevices();
    setDevices(all.filter(device => device.kind === 'audiooutput' && device.deviceId && device.deviceId !== 'default'));
  }
  useEffect(() => { void refresh().catch(() => undefined); }, [active]);
  return <div className="notice compact" style={{ flexWrap: 'wrap' }}>
    <Volume2 size={16} />
    <label htmlFor="speaker-output">Speaker</label>
    <select id="speaker-output" value={selected} onChange={async event => {
      const id = event.target.value;
      try { await select(id); setSelected(id); setMessage('Output selected. Use Test speaker to check sound.'); }
      catch (error) { setMessage(error instanceof Error ? error.message : 'Unable to select this speaker.'); }
    }}>
      <option value="">System default</option>
      {devices.map((device, index) => <option key={device.deviceId} value={device.deviceId}>{device.label || `Speaker ${index + 1}`}</option>)}
    </select>
    <Button variant="secondary" size="sm" disabled={testing} onClick={async () => {
      setTesting(true); setMessage('');
      try {
        await test(); await refresh();
        setMessage('Test tone sent. If silent, check the selected speaker, browser site sound and system volume.');
      } catch (error) { setMessage(error instanceof Error ? error.message : 'Unable to start audio output.'); }
      finally { setTesting(false); }
    }}>{testing ? 'Testing speaker…' : 'Test speaker'}</Button>
    {message && <span role="status">{message}</span>}
  </div>;
}

export default function App() {
  const voice = useSession();
  const [panel, setPanel] = useState<Panel>('workspace');
  const [modal, setModal] = useState<'login' | 'summary' | 'help' | null>(null);
  const [token, setToken] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loginBusy, setLoginBusy] = useState(false);
  const [demoText, setDemoText] = useState('');
  const [history, setHistory] = useState<Record<string, unknown>[]>([]);
  const [historyError, setHistoryError] = useState('');
  const [historyBusy, setHistoryBusy] = useState(false);
  const [tick, setTick] = useState(Date.now());
  const transcriptEnd = useRef<HTMLDivElement>(null);
  const demo = (voice.session?.mode ?? voice.health?.mode) !== 'live';
  const speechComponent = voice.health?.components?.speech;
  const qwenSpeech = voice.session?.config.speech_provider === 'qwen' || (typeof speechComponent === 'object' && speechComponent !== null && 'provider' in speechComponent && speechComponent.provider === 'qwen');
  const phone = voice.session?.transport === 'phone';
  const active = !!voice.session && !['idle', 'ended', 'connecting'].includes(voice.status);
  const liveVoice = (active ? voice.session?.config.voice_provider : voice.voiceProvider) === 'gpt_live';
  const farsi = !demo && (active ? voice.session?.config.language : voice.health?.language) === 'fa';
  const canSend = active && voice.connected && !['thinking', 'speaking', 'paused'].includes(voice.status);
  const showStop = active || voice.status === 'connecting';
  const modeLabel = voice.healthError ? 'Server offline' : demo ? 'Demo environment' : 'Live environment';
  const decision = voice.decision;
  const decisionAge = decision ? Math.max(0, Math.floor(((decision.age_ms ?? 0) + tick - (decision.received_at ?? tick)) / 1000)) : 0;
  const validDecision = decision?.status === 'available' && decision.evidence === true && decision.frustration_value != null;

  useEffect(() => { transcriptEnd.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }, [voice.turns]);
  useEffect(() => { const timer = setInterval(() => setTick(Date.now()), 1000); return () => clearInterval(timer); }, []);

  const loadHistory = async () => {
    setPanel('sessions'); setHistoryBusy(true); setHistoryError('');
    try {
      if (demo) await api('/auth/demo', {}).catch(() => undefined);
      const result = await api<Record<string, unknown>[] | { sessions: Record<string, unknown>[] }>('/sessions');
      setHistory(Array.isArray(result) ? result : result.sessions ?? []);
    } catch (e) { setHistoryError(e instanceof Error ? e.message : 'Unable to load sessions.'); }
    finally { setHistoryBusy(false); }
  };

  const submitDemo = (text: string) => { if (!text.trim() || !canSend) return; voice.sendDemo(text.trim()); setDemoText(''); };
  const makeSummary = async () => { await voice.summarize(); setModal('summary'); };
  const statusCopy: Record<string, [string, string]> = {
    idle: ['Ready when you are.', demo ? 'Explore a sample conversation, then connect your voice stack.' : 'Start a session and speak naturally. You can interrupt at any time.'],
    connecting: ['Opening your session.', 'Establishing a secure connection to the conversation engine.'],
    listening: [demo ? 'Your turn.' : voice.muted ? 'Microphone is muted.' : 'I’m listening.', demo ? 'Send a sample utterance below to move the conversation forward.' : voice.muted ? 'Unmute when you’re ready to continue.' : 'Speak naturally. The agent will respond after a brief pause.'],
    thinking: ['A moment to think.', demo ? 'Running the sample conversation and local tools.' : 'Transcribing, checking context, and preparing a short reply.'],
    speaking: [demo ? 'Sample response.' : 'Cadence is speaking.', demo ? 'This environment produces text events, without synthesized audio.' : 'Go ahead and speak to interrupt, or use the interrupt control.'],
    paused: ['Conversation paused.', 'The microphone is off. Resume explicitly to continue.'],
    ended: ['That’s a wrap.', 'Review the conversation, create a summary, or start a fresh session.'],
  };
  const [statusTitle, statusDescription] = statusCopy[voice.status] ?? statusCopy.idle;

  return <div className="app-shell">
    <aside className="sidebar">
      <a className="brand" href="#workspace" onClick={e => { e.preventDefault(); setPanel('workspace'); }}><Brand /><span>cadence<span className="brand-dot">.</span></span></a>
      <div className="workspace-switch"><div className="workspace-avatar">C</div><div><strong>Voice studio</strong><span>Personal workspace</span></div><ChevronDown size={15} /></div>
      <span className="nav-label">WORKSPACE</span>
      <nav aria-label="Main navigation">
        <button className={cn('nav-item', panel === 'workspace' && 'selected')} onClick={() => setPanel('workspace')}><AudioLines size={19} /><span>Voice lab</span><span className="nav-dot" /></button>
        <button className={cn('nav-item', panel === 'sessions' && 'selected')} onClick={() => void loadHistory()}><History size={18} /><span>Sessions</span></button>
        <button className={cn('nav-item', panel === 'phone' && 'selected')} onClick={() => setPanel('phone')}><Phone size={18} /><span>Phone tests</span></button>
        <button className={cn('nav-item', panel === 'setup' && 'selected')} onClick={() => setPanel('setup')}><SlidersHorizontal size={18} /><span>Configuration</span></button>
      </nav>
      <div className="sidebar-note"><div className="small-icon"><Headphones size={19} /></div><h3>Good conversations<br />start with listening.</h3><p>A focused space to test your business voice agent.</p><button onClick={() => setModal('help')}>How it works <ArrowRight size={14} /></button></div>
      <div className="sidebar-bottom"><div className="pilot-label"><span className="status-dot" />{farsi ? 'فارسی' : 'English pilot'} <span>v0.1</span></div><button className="operator" onClick={() => setModal('login')}><div className="operator-avatar">OP</div><div><strong>Operator access</strong><span>Secure local workspace</span></div><MoreHorizontal size={17} /></button></div>
    </aside>

    <main className="main">
      <header className="topbar"><div className="breadcrumb">Workspace<ChevronRight size={13} /><strong>{panel === 'workspace' ? 'Voice lab' : panel === 'sessions' ? 'Sessions' : panel === 'phone' ? 'Phone tests' : 'Configuration'}</strong></div><div className="topbar-right"><span className={cn('environment-pill', voice.healthError && 'offline')}><span className="status-dot" />{modeLabel}</span><button className="icon-link" onClick={() => setModal('help')} aria-label="Help"><CircleHelp size={19} /></button></div></header>

      <div className="page-content">
        <div className="page-heading"><div><div className="eyebrow">{panel === 'workspace' ? 'LISTEN. RESPOND. REFINE.' : panel === 'sessions' ? 'THE CONVERSATION RECORD' : panel === 'phone' ? 'THE SAME AGENT, ON THE LINE' : 'UNDER THE HOOD'}</div><h1>{panel === 'workspace' ? 'Voice lab' : panel === 'sessions' ? 'Your sessions' : panel === 'phone' ? 'Phone tests' : 'A small, capable stack.'}</h1><p>{panel === 'workspace' ? 'A clear view of every turn, from the first word to the last.' : panel === 'sessions' ? 'Conversation events, tool outcomes, and the evidence behind them.' : panel === 'phone' ? 'One inbound route. Explicit, controlled outbound calls.' : 'The essentials for a natural back-and-forth, with room to improve.'}</p></div>
          {panel === 'workspace' && <Button variant="secondary" onClick={() => void voice.exportSession()} disabled={!voice.session}><ArrowDownToLine size={16} />Export session</Button>}
          {panel === 'sessions' && <Button variant="secondary" onClick={() => void loadHistory()} disabled={historyBusy}><RefreshCw size={15} className={historyBusy ? 'spin' : ''} />Refresh</Button>}
        </div>

        {voice.healthError && <div className="error-banner"><WifiOff size={18} /><div><strong>The application server is offline.</strong><span>Start the Cadence backend to connect this dashboard. Your session controls will be available when it returns.</span></div><Button variant="ghost" size="sm" onClick={() => void voice.refreshHealth()}>Retry</Button></div>}
        {voice.error && <div className="error-banner" role="alert"><Info size={18} /><div>{voice.error}</div><button className="icon-link" onClick={voice.dismissError} aria-label="Dismiss error"><X size={16} /></button></div>}

        {panel === 'setup' && <><AgentSettings active={showStop} demo={demo} onSaved={() => void voice.refreshHealth()} onSignIn={() => setModal('login')}/><SetupPanel health={voice.health} config={voice.session?.config ?? {}} onLogin={() => setModal('login')} /></>}
        {panel === 'phone' && <PhonePanel demo={demo} active={active} onSignIn={() => setModal('login')} onSessions={() => void loadHistory()} onMonitor={async (id, credential) => { await voice.monitor(id, credential); setPanel('workspace'); }} />}
        {panel === 'sessions' && <section className="card history-card"><div className="card-heading"><History size={18} /><h2>Recent sessions</h2><span className="count-badge">{history.length}</span></div>{historyError && <div className="notice">{historyError}<Button variant="ghost" size="sm" onClick={() => setModal('login')}>Sign in</Button></div>}{historyBusy ? <div className="empty-state"><LoaderCircle className="spin" size={24} /><p>Loading sessions…</p></div> : !history.length ? <div className="empty-state"><div className="empty-icon"><History size={24} /></div><h3>Your first conversation starts here.</h3><p>Completed and active sessions appear here with their saved events.</p><Button variant="secondary" onClick={() => setPanel('workspace')}>Open voice lab <ArrowRight size={14} /></Button></div> : <div className="session-list">{history.map((s, i) => { const id = String(s.session_id ?? s.id ?? i); return <div className="session-row" key={id}><div className="session-row-icon">{s.transport === 'phone' ? <Phone size={18} /> : <AudioLines size={18} />}</div><div><strong>Session {id.slice(0, 8)}</strong><span>{s.created_at ? new Date(String(s.created_at)).toLocaleString() : 'Time unavailable'}</span></div><span className="muted">{String(s.mode ?? 'live')}</span><span className="mini-badge">{String(s.status ?? (s.ended_at ? 'ended' : 'active'))}</span>{s.transport === 'phone' && s.status === 'active' && <Button variant="secondary" size="sm" disabled={voice.busy} onClick={async () => { await voice.monitor(id); setPanel('workspace'); }}>Monitor</Button>}<Button variant="ghost" size="icon" onClick={() => void voice.exportSession(id)} aria-label={`Export session ${id.slice(0, 8)}`}><ArrowDownToLine size={17} /></Button></div>; })}</div>}</section>}

        {panel === 'workspace' && <>
          <div className="stack-strip"><div><span className="stack-icon"><Volume2 size={15} /></span><span>{liveVoice ? `GPT-Live · ${active ? voice.session?.config.live_model : voice.voiceModel}` : qwenSpeech ? 'Qwen speech · Singapore' : 'Chatterbox Turbo'}</span><span className="mini-badge">{farsi ? 'فارسی' : 'English'}</span></div><span className="strip-divider" /><div><Waves size={15} /><span>{liveVoice ? 'WebRTC audio' : 'WebSocket audio'}</span></div><span className="strip-divider" /><div><ShieldCheck size={15} /><span>Single-session pilot</span></div><div className="stack-right"><span className={cn('status-dot', (!voice.ready || voice.healthError) && 'dim')} />{voice.healthError ? 'Disconnected' : voice.ready ? demo ? 'Demo server ready' : 'Runtime configured' : 'Configuration needed'}</div></div>
          {!demo && <div className="notice compact" style={{flexWrap: 'wrap', gap: 16}}><label>Voice provider <select aria-label="Voice provider" disabled={showStop || voice.busy} value={voice.voiceProvider} onChange={e => voice.selectVoiceProvider(e.target.value)}>{voice.health?.voice_profiles?.map(profile => <option key={profile.id} value={profile.id}>{profile.label}</option>)}</select></label>{voice.profile?.models.length ? <label>Model <select aria-label="Voice model" disabled={showStop || voice.busy} value={voice.voiceModel} onChange={e => voice.setVoiceModel(e.target.value)}>{voice.profile.models.map(model => <option key={model}>{model}</option>)}</select></label> : null}{!voice.ready && <span>{voice.profile?.reason}</span>}</div>}
          {!demo && voice.session?.config.business_name != null && <div className="notice compact"><BookOpen size={16}/><span>{voice.session.config.business_sample_data ? 'Sample business' : 'Business'}: {String(voice.session.config.business_name)} · {String(voice.session.config.business_source)}</span></div>}
          {!demo && <SpeakerControls test={voice.testSpeaker} select={voice.selectSpeaker} active={active} />}

          <div className="workspace-grid">
            <div className="primary-column">
              <section className={cn('voice-card', active && 'session-active')}>
                <div className="voice-card-top"><span className="card-eyebrow"><Radio size={15} />{active ? 'SESSION IN PROGRESS' : voice.status === 'ended' ? 'SESSION COMPLETE' : 'CONVERSATION SPACE'}</span><span className="session-timer"><span className={cn('status-dot', !active && 'dim')} />{duration(voice.elapsed)}</span></div>
                <div className="voice-center"><div className={cn('voice-orb', voice.status === 'speaking' && 'speaking')}><div className="orb-ring" /><Brand /><span className="orb-dot" /></div><h2>{phone && voice.status === 'listening' ? 'Listening on the call.' : liveVoice && active && voice.status === 'listening' ? 'Live conversation.' : statusTitle}</h2><p>{phone ? 'Phone audio runs through the provider. Monitor this conversation and control playback here.' : liveVoice && active ? 'Listen and speak naturally. Captions are separate from verified playback.' : statusDescription}</p></div>
                <Signal level={voice.level} active={active && !voice.muted && !demo && !phone} sample={demo && active && ['thinking', 'speaking'].includes(voice.status)} />
                <div className="voice-actions">
                  {!showStop ? <Button className="start-session" onClick={() => void voice.start()} disabled={voice.busy || voice.healthError || !voice.ready}>{voice.busy ? <LoaderCircle size={17} className="spin" /> : <Play size={16} fill="currentColor" />}{demo ? 'Start sample session' : 'Start conversation'}</Button> : <>
                    {voice.status === 'paused' ? <Button className="start-session" onClick={() => void voice.resume()} disabled={voice.busy}><Play size={16} />Resume {demo || phone ? 'session' : 'microphone'}</Button> : <Button className="control-button" variant="secondary" onClick={voice.toggleMute} disabled={demo || phone || voice.busy} aria-pressed={voice.muted} title={phone ? 'Browser microphone is disabled during phone calls' : demo ? 'Microphone is disabled in simulation mode' : 'Toggle microphone'}>{voice.muted ? <MicOff size={17} /> : <Mic size={17} />}{voice.muted ? 'Unmute' : 'Mute'}</Button>}
                    <Button className="control-button" variant="secondary" onClick={voice.interrupt} disabled={!voice.connected || voice.busy}><Square size={13} />Interrupt</Button><Button className="end-session" variant="danger" onClick={() => void voice.stop()} disabled={voice.busy}>{voice.busy ? <LoaderCircle size={15} className="spin" /> : <Phone size={16} />}End session</Button>
                  </>}
                </div>
                <div className="voice-footnote">{demo ? <><Info size={12} />Simulation · no microphone or synthesized audio</> : phone ? <><Phone size={12} />Phone audio · browser microphone disabled</> : <><Headphones size={13} />Headphones recommended · audio stays in memory</>}</div>
                <div className="voice-card-bottom"><span><span className={cn('connection-dot', voice.connected && 'connected')} />{voice.connected ? 'Connected' : voice.status === 'ended' ? 'Session ended' : 'Waiting to connect'}</span><span>{voice.session ? `SESSION ${voice.session.session_id.slice(0, 8).toUpperCase()}` : '16 kHz input / PCM16'}</span></div>
              </section>

              <section className="card conversation-card">
                <div className="card-heading"><div className="heading-icon"><BookOpen size={17} /></div><h2>Conversation</h2><span className="count-badge">{voice.turns.length}</span><span className="card-heading-right"><span className={cn('status-dot', !active && 'dim')} />{active ? 'Live events' : 'Transcript'}</span></div>
                <div className="transcript" role="log" aria-label="Conversation transcript" aria-live="polite">
                  {!voice.turns.length ? <div className="empty-state transcript-empty"><div className="transcript-illustration"><span /><span /><span /><AudioLines size={23} /></div><h3>A little space for a good conversation.</h3><p>{demo ? 'Start a sample session to try business questions, callback requests, and interruption controls.' : 'Your words and the agent’s replies appear here, with a clear record of what was actually played.'}</p><div className="empty-tags"><span><Check size={12} />Final transcripts</span><span><Check size={12} />Playback-aware history</span></div></div> : voice.turns.map(t => <TranscriptTurn key={t.id} turn={t} demo={demo} />)}<div ref={transcriptEnd} />
                  {(voice.status === 'thinking' || voice.filler) && <div className="thinking-row"><LoaderCircle size={14} className="spin" />{voice.filler ? `Cadence: ${voice.filler}` : 'Preparing a response…'}</div>}
                </div>
                {demo && <div className="sample-panel"><div className="sample-panel-heading"><span><Code2 size={13} />SAMPLE INPUT</span><span>Text events · local tools</span></div><div className="sample-chips"><button disabled={!canSend} onClick={() => submitDemo('What services do you offer?')}>Explore services <ArrowRight size={12} /></button><button disabled={!canSend} onClick={() => submitDemo('What are your opening hours?')}>Opening hours <ArrowRight size={12} /></button><button disabled={!canSend} onClick={() => submitDemo('I would like a callback.')}>Request a callback <ArrowRight size={12} /></button></div><form className="sample-input" onSubmit={e => { e.preventDefault(); submitDemo(demoText); }}><input aria-label="Sample caller utterance" placeholder={active ? 'Type a sample caller utterance…' : 'Start a sample session to try a conversation…'} value={demoText} onChange={e => setDemoText(e.target.value)} disabled={!canSend} maxLength={2000} /><Button type="submit" variant="ghost" size="icon" disabled={!canSend || !demoText.trim()} aria-label="Send sample utterance"><ArrowRight size={18} /></Button></form><div className="sample-help">Callback example: <button disabled={!canSend} onClick={() => setDemoText('Alex Morgan; alex@example.com; a new website')}>Alex Morgan; alex@example.com; a new website</button>. Confirm the readback with “Yes, please”.</div></div>}
                <div className="transcript-footer"><span><LockKeyhole size={12} />Only completed phrases enter heard history</span><span>{voice.eventCount} events</span></div>
              </section>
            </div>

            <div className="insights-column">
              <section className="card decision-card"><div className="card-heading"><div className="heading-icon"><Activity size={17} /></div><h2>Conversation signals</h2><span className="info-help" title="Audio decisions describe perceived expression. The rubric is not a probability or a diagnosis."><Info size={14} /></span></div>
                <div className="decision-heading"><span>Perceived frustration</span><span className={cn('mini-badge', validDecision ? 'badge-green' : '')}>{decision?.simulated ? 'Sample' : validDecision ? 'Audio evidence' : decision ? 'Unavailable' : 'Awaiting audio'}</span></div>
                <div className="score-row"><strong>{validDecision ? decision.frustration_value : '—'}</strong><span>/ 100 <span>rubric value</span></span><div className="score-glyph"><Activity size={25} /></div></div>
                <div className="rubric-bar">{[0, 1, 2, 3, 4].map(n => <span key={n} className={cn(validDecision && n <= (decision?.frustration_score ?? -1) && 'filled')} />)}</div><div className="rubric-labels"><span>None</span><span>Very strong</span></div>
                <div className="decision-style"><span className="field-label">Response style</span><div><span className="style-dot" /><strong>{readable(decision?.style ?? 'neutral_concise')}</strong></div><p>{decision?.business_decision ? 'Audio emotion analysis is unavailable. Transcript decisions are shown below.' : decision?.reason ?? 'Decisions will appear after the caller speaks. Missing evidence is never treated as a zero score.'}</p></div>
                {decision?.business_decision && <div className="decision-style"><span className="field-label">Transcript decision · Singapore</span><p>{decision.business_decision.status === 'available' ? `Intent: ${readable(decision.business_decision.intent?.choice ?? 'unknown')}` : 'Business decision unavailable.'}</p><p>Text evidence only. Vocal emotion is not evaluated.</p></div>}
                <div className="decision-footer"><span><ShieldCheck size={12} />{voice.session?.config?.decision_adaptation === true ? 'Conservative adaptation' : 'Observe only'}</span><span>{decision ? `Turn ${decision.source_turn} · ${decisionAge}s ago` : 'No evidence yet'}</span></div>
              </section>

              <section className="card performance-card"><div className="card-heading"><div className="heading-icon"><Zap size={17} /></div><h2>Performance</h2>{voice.metrics.simulated && <span className="mini-badge">Sample</span>}</div><div className="latency-feature"><div><span>{liveVoice ? 'Readback playback · ack' : 'Reply playback · ack'}</span><strong>{milliseconds(voice.metrics.first_audio_ms)}</strong></div><span className="latency-icon"><Clock3 size={23} /></span></div><p className="metric-note">{liveVoice ? 'Native replies use WebRTC; only application readbacks have rendered acknowledgments.' : 'Server time to playback acknowledgment; includes return network delay.'}</p>
                <div className="timing-bars">{[['Transcription', voice.metrics.asr_ms, 'bar-asr'], ['First model text', voice.metrics.llm_first_text_ms, 'bar-llm'], [voice.metrics.tts_first_chunk_ms == null ? 'First phrase synthesis' : 'First speech chunk', voice.metrics.tts_first_chunk_ms ?? voice.metrics.tts_first_phrase_ms, 'bar-tts']] .map(([label, value, style]) => <div className="timing-row" key={String(label)}><div><span>{label}</span><strong>{milliseconds(value as number | undefined)}</strong></div><div className="timing-track"><span className={String(style)} style={{ width: value == null ? '0%' : `${Math.max(2, Math.min(100, (Number(value) / 2000) * 100))}%` }} /></div></div>)}</div>
                <div className="stop-metric"><span>Interrupt → clear ack</span><strong>{milliseconds(voice.metrics.playback_stop_ms)}</strong></div>
                {voice.metrics.endpoint_wait_ms != null && <div className="stop-metric"><span>Turn decision wait</span><strong>{milliseconds(voice.metrics.endpoint_wait_ms)}</strong></div>}
                {voice.metrics.filler_first_audio_ms != null && <div className="stop-metric"><span>Filler playback · ack</span><strong>{milliseconds(voice.metrics.filler_first_audio_ms)}</strong></div>}
                {voice.metrics.playback_underrun_events != null && <div className="stop-metric"><span>Playback gaps · browser</span><strong>{voice.metrics.playback_underrun_events} · {milliseconds(voice.metrics.playback_underrun_ms)}</strong></div>}
              </section>

              <section className="card cost-card"><div className="card-heading"><span className="dollar-icon">$</span><h2>Session cost</h2><span className="mini-badge">Estimated</span></div><div className="cost-total">{money(voice.metrics.total_cost_usd)}<span>USD</span></div><div className="cost-breakdown"><div><span>GPU allocation</span><strong>{money(voice.metrics.gpu_cost_usd)}</strong></div><div><span>Model APIs</span><strong>{money(voice.metrics.api_cost_usd)}</strong></div>{voice.metrics.live_voice_cost_usd != null && <div><span>Live voice</span><strong>{money(voice.metrics.live_voice_cost_usd)}</strong></div>}<div><span>Phone usage</span><strong>{money(voice.metrics.phone_cost_usd)}</strong></div></div><div className="cost-footnote">{demo ? 'Sample mode does not invoke paid model APIs.' : qwenSpeech ? 'Estimate excludes hosted speech charges. Provider bills remain authoritative.' : 'Session allocation estimate. Provider bills remain authoritative.'}</div></section>
            </div>

            <section className="card tools-card"><div className="card-heading"><div className="heading-icon"><Wrench size={17} /></div><h2>Tool activity</h2><span className="count-badge">{voice.tools.length}</span><span className="card-heading-right">Verified actions</span></div>{voice.tools.length ? <div className="tool-list">{voice.tools.map(t => <details className="tool-item" key={t.id}><summary><span className={cn('tool-status-icon', ['failed', 'error'].includes(t.status) && 'failed')}>{t.status === 'running' ? <LoaderCircle size={15} className="spin" /> : ['failed', 'error'].includes(t.status) ? <X size={15} /> : <Check size={15} />}</span><div><strong>{readable(t.name)}</strong><span>{t.result?.request_id ? `Request ${String(t.result.request_id).slice(0, 16)}` : t.error ?? (t.status === 'running' ? 'In progress' : 'Completed')}</span></div><span className="mini-badge">{t.status}</span><ChevronDown size={14} /></summary><pre>{JSON.stringify({ arguments: t.arguments, result: t.result, error: t.error }, null, 2)}</pre></details>)}</div> : <div className="tools-empty"><div className="tool-connector"><span><BookOpen size={17} /></span><i /><span><Phone size={17} /></span></div><div><h3>Useful actions, a clear record.</h3><p>Business lookups and confirmed callback requests appear here.</p></div></div>}</section>

            <section className="summary-card"><div className="summary-card-head"><div className="summary-icon"><Sparkles size={20} /></div><span>THE BIG PICTURE</span></div><h2>A conversation,<br />neatly wrapped up.</h2><p>{voice.summary ? 'Your summary is ready: the request, actions taken, and anything still open.' : 'Turn this session into a clear record of what was asked and what happened next.'}</p><Button variant="secondary" onClick={() => voice.summary ? setModal('summary') : void makeSummary()} disabled={!voice.turns.length || active || voice.summaryBusy}>{voice.summaryBusy ? <LoaderCircle size={15} className="spin" /> : <Sparkles size={15} />}{voice.summary ? 'View summary' : 'Generate summary'}<ArrowRight size={14} /></Button>{active && <span className="summary-hint">Available after the session ends</span>}</section>
          </div>
          <footer className="page-footer"><span><Brand small />Built for the back-and-forth.</span><span>{liveVoice ? 'OpenAI Live · PydanticAI' : qwenSpeech ? 'Qwen · PydanticAI · Pipecat' : 'Chatterbox · PydanticAI · Pipecat'}</span></footer>
        </>}
      </div>
    </main>

    {modal === 'login' && <Modal title="Operator sign in" subtitle="Use the operator token configured on your application server." onClose={() => setModal(null)}><form className="login-form" onSubmit={async e => { e.preventDefault(); setLoginBusy(true); setLoginError(''); try { await voice.login(token); setToken(''); setModal(null); } catch (error) { setLoginError(error instanceof Error ? error.message : 'Sign in failed.'); } finally { setLoginBusy(false); } }}><label htmlFor="operator-token">Operator token</label><input id="operator-token" type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} placeholder="Enter your server operator token" required autoFocus />{loginError && <p className="form-error" role="alert">{loginError}</p>}<Button type="submit" disabled={loginBusy || !token}>{loginBusy ? <LoaderCircle className="spin" size={16} /> : <LockKeyhole size={15} />}Sign in</Button><p>Access is kept in a secure session cookie. Your token is never saved in browser storage.</p></form></Modal>}
    {modal === 'summary' && <Modal title="Session summary" subtitle={voice.session ? `Session ${voice.session.session_id.slice(0, 8)} · ${duration(voice.elapsed)}` : undefined} onClose={() => setModal(null)}>{voice.summary ? <SummaryContent summary={voice.summary} /> : <div className="empty-state"><p>{voice.error ?? 'No summary is available yet.'}</p><Button onClick={() => void voice.summarize()} disabled={voice.summaryBusy}>Try again</Button></div>}</Modal>}
    {modal === 'help' && <Modal title="A clear view of the conversation" subtitle="Cadence is a single-session English voice agent pilot." onClose={() => setModal(null)}><div className="help-content"><div><span className="help-step">1</span><div><h3>Start small</h3><p>Use the sample session to explore questions, tool calls, interruption events, and summaries. Sample mode is a deterministic simulation with no microphone or model calls.</p></div></div><div><span className="help-step">2</span><div><h3>Connect the real voice stack</h3><p>Configure the server with your Gemini key and warmed GPU speech worker. Set live mode, sign in, and allow microphone access. Use headphones for your first tests.</p></div></div><div><span className="help-step">3</span><div><h3>Listen, interrupt, and measure</h3><p>Keep speaking to interrupt the agent, or press Interrupt. Only fully played phrases become heard history. Export the session to inspect exact events and tool outcomes.</p></div></div><div className="notice compact"><Info size={16} />Audio signals describe perceived expression, not private emotional states. Missing evidence stays unavailable.</div></div></Modal>}
  </div>;
}
