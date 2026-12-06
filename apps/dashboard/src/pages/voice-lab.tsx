import { useEffect, useRef, useState } from 'react';
import { ArrowRight, AudioLines, BookOpen, Check, Clock3, Headphones, Info, Keyboard, LoaderCircle, MessageSquare, Mic, MicOff, Phone, Play, Square, Zap } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Badge, Brand, Card, PageHeading, TranscriptTurn } from '../components/primitives';
import type { useSession } from '../hooks/use-session';
import type { ConsoleState } from '../hooks/use-console';
import { cost, LANGUAGES, MANNERS, seconds, speedWord, TIMINGS, titleCase, type AgentConfig } from '../lib/console';
import { cn, duration } from '../lib/utils';

type Voice = ReturnType<typeof useSession>;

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

const SUGGESTIONS = {
  en: ['What are your opening hours?', 'What services do you offer?', 'I would like a callback.', 'Do you sell gift cards?'],
  fa: ['ساعت کاری شما چیست؟', 'چه خدماتی ارائه می‌دهید؟', 'لطفاً با من تماس بگیرید.', 'کارت هدیه دارید؟'],
};

export function VoiceLab({ voice, console: c, variant, setVariant, onNavigate, onGoLive }: {
  voice: Voice; console: ConsoleState; variant: 'live' | 'draft'; setVariant: (v: 'live' | 'draft') => void;
  onNavigate: (page: 'agent' | 'conversations') => void; onGoLive: () => void;
}) {
  const [demoText, setDemoText] = useState('');
  const [testLanguage, setTestLanguage] = useState<'fa' | 'en' | null>(null);
  const transcriptEnd = useRef<HTMLDivElement>(null);
  const demo = (voice.session?.mode ?? voice.health?.mode) !== 'live';
  const phone = voice.session?.transport === 'phone';
  const active = !!voice.session && !['idle', 'ended', 'connecting'].includes(voice.status);
  const showStop = active || voice.status === 'connecting';
  const canSend = active && voice.connected && !['thinking', 'speaking', 'paused'].includes(voice.status);
  const liveVoice = (active ? voice.session?.config.voice_provider : voice.voiceProvider) === 'gpt_live';
  const testing = active || voice.status === 'ended' ? (voice.session?.config.configuration_variant === 'draft' ? 'draft' : 'live') : variant;
  const tested: AgentConfig | null = testing === 'draft' ? c.working : c.live;
  const profiles = voice.health?.voice_profiles ?? [];
  const engine = profiles.find(p => p.id === voice.voiceProvider);
  const supports = (lang: string) => !engine?.languages || engine.languages.includes(lang);
  const sessionLanguage = voice.session?.config.language as 'fa' | 'en' | undefined;
  const chosen = testLanguage ?? tested?.language ?? 'en';
  // During or after a conversation, show what it actually used.
  const language: 'fa' | 'en' = (active || voice.status === 'ended') && sessionLanguage ? sessionLanguage : supports(chosen) ? chosen : 'en';
  const pickEngine = (id: string) => {
    voice.selectVoiceProvider(id);
    const next = profiles.find(p => p.id === id);
    if (next?.languages && !next.languages.includes(language)) setTestLanguage(next.languages[0] as 'fa' | 'en');
  };
  const m = voice.metrics;
  useEffect(() => { transcriptEnd.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }, [voice.turns]);
  useEffect(() => { if (voice.status === 'ended') { void c.loadCalls(); void c.loadUsage(); } }, [voice.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const submitDemo = (text: string) => { if (!text.trim() || !canSend) return; voice.sendDemo(text.trim()); setDemoText(''); };
  const copy: Record<string, [string, string]> = {
    idle: ['Ready when you are.', demo ? 'Start a sample conversation and type what a caller would say.' : 'Speak like a caller would. Use headphones for the clearest test.'],
    connecting: ['Opening your conversation.', 'Connecting securely to your agent.'],
    listening: [demo ? 'Your turn.' : voice.muted ? 'Your microphone is muted.' : 'I’m listening.', demo ? 'Type a caller’s question below, or pick one.' : voice.muted ? 'Unmute when you’re ready to continue.' : 'Speak naturally. You can interrupt at any time.'],
    thinking: ['A moment to think.', 'Checking what your agent knows and preparing a reply.'],
    speaking: [demo ? 'Here’s the reply.' : 'Your agent is speaking.', demo ? 'Sample mode shows text only, without audio.' : 'Start speaking to interrupt, or press Interrupt.'],
    paused: ['Conversation paused.', 'The microphone is off. Press Resume to continue.'],
    ended: ['That’s a wrap.', 'Read it back below, or find it later in Conversations.'],
  };
  const [title, description] = copy[voice.status] ?? copy.idle;
  const replyMs = m.first_audio_ms;
  const bars: [string, number | undefined][] = [['Hearing the caller', m.asr_ms], ['Thinking', m.llm_first_text_ms], ['Starting to speak', m.tts_first_chunk_ms ?? m.tts_first_phrase_ms]];
  const usage = c.usage;

  return <>
    <PageHeading eyebrow="VOICE LAB" title="Talk to your agent." description={demo ? 'Try your agent here before callers reach it. Sample mode uses typed text and makes no paid calls.' : 'Try your changes here before callers hear them. Nothing you say is recorded.'}>
      <div className="segmented" role="radiogroup" aria-label="Version to test">
        <button role="radio" aria-checked={testing === 'draft'} className={cn(testing === 'draft' && 'selected')} disabled={showStop || !c.hasDraft} title={c.hasDraft ? undefined : 'You have no changes waiting'} onClick={() => setVariant('draft')}>{c.hasDraft && <span className="draft-dot" />}Your draft</button>
        <button role="radio" aria-checked={testing === 'live'} className={cn(testing === 'live' && 'selected')} disabled={showStop} onClick={() => setVariant('live')}>Live version</button>
      </div>
    </PageHeading>

    {!demo && <div className="test-setup" aria-label="Test setup">
      <div className="setup-group"><span className="setup-label">VOICE ENGINE</span><div className="segmented" role="radiogroup" aria-label="Voice engine">
        {profiles.map(p => <button key={p.id} role="radio" aria-checked={voice.voiceProvider === p.id} className={cn(voice.voiceProvider === p.id && 'selected')} disabled={showStop || voice.busy} title={p.ready ? undefined : p.reason} onClick={() => pickEngine(p.id)}>{p.id === 'gpt_live' ? 'GPT-Live' : 'Qwen'}{!p.ready && <span className="not-ready">not set up</span>}</button>)}
      </div></div>
      <div className="setup-group"><span className="setup-label">LANGUAGE</span><div className="segmented" role="radiogroup" aria-label="Language">
        {(['fa', 'en'] as const).map(id => <button key={id} role="radio" aria-checked={language === id} className={cn(language === id && 'selected')} disabled={showStop || voice.busy || !supports(id)} title={supports(id) ? undefined : 'Farsi needs GPT-Live'} onClick={() => setTestLanguage(id)}>{id === 'fa' ? 'فارسی · Farsi' : 'English'}</button>)}
      </div></div>
      <span className="setup-note">{!supports('fa') ? 'Farsi needs GPT-Live' : tested && language !== tested.language ? `For this test only · your agent is set to ${LANGUAGES[tested.language]}` : 'For this test only · Qwen speaks English only'}</span>
    </div>}

    <div className="workspace-grid">
      <div className="primary-column">
        <section className={cn('voice-card', active && 'session-active')}>
          <div className="voice-card-top"><span className="card-eyebrow">{phone ? 'WATCHING A PHONE CALL' : testing === 'draft' ? 'TESTING YOUR DRAFT' : 'TESTING THE LIVE VERSION'}</span><span className="session-timer"><span className={cn('status-dot', !active && 'dim')} />{duration(voice.elapsed)}</span></div>
          <div className="voice-center"><div className={cn('voice-orb', voice.status === 'speaking' && 'speaking')}><div className="orb-ring" /><Brand /><span className="orb-dot" /></div>
            <h2>{phone && voice.status === 'listening' ? 'Listening on the call.' : title}</h2><p>{phone ? 'The caller is on the phone. You can follow along and interrupt from here.' : description}</p></div>
          <Signal level={voice.level} active={active && !voice.muted && !demo && !phone} sample={demo && active && ['thinking', 'speaking'].includes(voice.status)} />
          <div className="voice-actions">
            {!showStop ? <Button className="start-session" onClick={() => void voice.start(testing, demo ? undefined : language)} disabled={voice.busy || voice.healthError || !voice.ready || (testing === 'draft' && !c.hasDraft)}>
              {voice.busy ? <LoaderCircle size={17} className="spin" /> : demo ? <Play size={16} fill="currentColor" /> : <AudioLines size={16} />}{demo ? 'Start sample conversation' : 'Start talking'}</Button> : <>
              {voice.status === 'paused' ? <Button className="start-session" onClick={() => void voice.resume()} disabled={voice.busy}><Play size={16} />Resume</Button>
                : <Button className="control-button" variant="secondary" onClick={voice.toggleMute} disabled={demo || phone || voice.busy} aria-pressed={voice.muted}>{voice.muted ? <MicOff size={17} /> : <Mic size={17} />}{voice.muted ? 'Unmute' : 'Mute'}</Button>}
              <Button className="control-button" variant="secondary" onClick={voice.interrupt} disabled={!voice.connected || voice.busy}><Square size={13} />Interrupt</Button>
              <Button className="end-session" variant="danger" onClick={() => void voice.stop()} disabled={voice.busy}>{voice.busy ? <LoaderCircle size={15} className="spin" /> : <Phone size={16} />}End</Button>
            </>}
          </div>
          <div className="voice-footnote">{!voice.ready && !voice.healthError && !demo ? <><Info size={12} />The voice engine isn’t set up yet. Details are in Advanced settings.</> : demo ? <><Keyboard size={12} />Sample mode · typed text, no microphone or audio</> : phone ? <><Phone size={12} />Phone audio · your microphone is off</> : <><Headphones size={13} />Headphones recommended · audio is never stored</>}</div>
          <div className="voice-card-bottom">
            <span className="voice-settings">{tested ? <>{LANGUAGES[language]}<i />Voice · {titleCase(tested.voice)}<i />{MANNERS[tested.manner][0]}<i />Replies: {TIMINGS[tested.reply_timing][0].toLowerCase()}</> : 'Loading your settings…'}</span>
            <button className="voice-link" onClick={() => onNavigate('agent')}>Change in Agent <ArrowRight size={12} /></button>
          </div>
        </section>

        <Card className="conversation-card" title="Conversation" icon={<BookOpen size={17} />} count={voice.turns.length} right={<><span className={cn('status-dot', !active && 'dim')} />{active ? 'Live' : 'Transcript'}</>}>
          <div className="transcript" role="log" aria-label="Conversation transcript" aria-live="polite">
            {!voice.turns.length ? <div className="empty-state transcript-empty"><div className="transcript-illustration"><span /><span /><span /><AudioLines size={23} /></div><h3>A little space for a good conversation.</h3><p>{demo ? 'Start a sample conversation, then try a question below.' : 'Your words and the agent’s replies appear here, marked when the caller actually heard them.'}</p></div>
              : voice.turns.map(t => <TranscriptTurn key={t.id} turn={t} demo={demo} />)}
            {(voice.status === 'thinking' || voice.filler) && <div className="thinking-row"><LoaderCircle size={14} className="spin" />{voice.filler ? `Agent: ${voice.filler}` : 'Preparing a reply…'}</div>}
            <div ref={transcriptEnd} />
          </div>
          <div className="sample-panel">
            <div className="sample-panel-heading"><span>{demo ? 'TRY ASKING' : 'TRY SAYING'}</span>{!demo && <span>Say it out loud</span>}</div>
            <div className="sample-chips">{SUGGESTIONS[demo ? 'en' : language].map(q => demo ? <button key={q} disabled={!canSend} onClick={() => submitDemo(q)}>{q}</button> : <span key={q} className="suggestion" dir="auto">{q}</span>)}</div>
            {demo && <><form className="sample-input" onSubmit={e => { e.preventDefault(); submitDemo(demoText); }}><input aria-label="What the caller says" placeholder={active ? 'Type what a caller would say…' : 'Start a sample conversation first…'} value={demoText} onChange={e => setDemoText(e.target.value)} disabled={!canSend} maxLength={2000} /><Button type="submit" variant="ghost" size="icon" disabled={!canSend || !demoText.trim()} aria-label="Send"><ArrowRight size={18} /></Button></form>
              <div className="sample-help">To book a callback, ask for one, then type <button disabled={!canSend} onClick={() => setDemoText('Alex Morgan; alex@example.com; a new website')}>Alex Morgan; alex@example.com; a new website</button> and confirm with “Yes, please”.</div></>}
          </div>
          {voice.status === 'ended' && voice.session && <div className="transcript-footer"><span><Check size={12} />Saved to Conversations</span><button className="text-link" onClick={() => onNavigate('conversations')}>Review it <ArrowRight size={12} /></button></div>}
        </Card>
      </div>

      <div className="insights-column">
        <Card className="performance-card" title="Performance" icon={<Zap size={17} />} right={m.simulated ? <Badge>Sample</Badge> : undefined}>
          <div className="latency-feature"><div><span>Reply speed</span><strong>{seconds(replyMs)}</strong></div><span className="latency-icon"><Clock3 size={21} /></span></div>
          <p className="metric-note">{replyMs == null ? (liveVoice ? 'The live voice engine speaks directly; speed is measured when it reads back callback details.' : demo ? 'Sample mode has no audio, so speed isn’t measured.' : 'Measured after your first question.') : `${speedWord(replyMs)} — from the caller finishing to the agent starting to speak.`}</p>
          <div className="timing-bars">{bars.map(([label, value]) => <div className="timing-row" key={label}><div><span>{label}</span><strong>{seconds(value)}</strong></div><div className="timing-track"><span style={{ width: value == null ? '0%' : `${Math.max(3, Math.min(100, (value / 2000) * 100))}%` }} /></div></div>)}</div>
          <div className="stop-metric"><span>Stopped when interrupted</span><strong>{seconds(m.playback_stop_ms)}</strong></div>
        </Card>

        <Card className="cost-card" title="Session cost" icon={<span className="dollar-icon">$</span>} right={<Badge>Estimated</Badge>}>
          <div className="cost-total">{cost(m.total_cost_usd ?? 0)}<span>USD · this conversation</span></div>
          <div className="cost-breakdown">
            <div><span>Voice</span><strong>{cost((m.live_voice_cost_usd ?? 0) + (m.gpu_cost_usd ?? 0))}</strong></div>
            <div><span>Answers</span><strong>{cost(m.api_cost_usd ?? 0)}</strong></div>
            <div><span>Phone</span><strong>{phone ? cost(m.phone_cost_usd) : '—'}</strong></div>
          </div>
          <div className="cost-footnote">{usage ? `This month: ${cost(usage.month_cost_usd)} of your ${cost(usage.project_budget_usd)} budget. ` : ''}{demo ? 'Sample mode makes no paid calls.' : usage?.speech_cost_excluded ? 'Speech-service charges are not included. Provider bills are final.' : 'Provider bills are final.'}</div>
        </Card>

        {c.hasDraft ? <section className="summary-card golive-card"><div className="summary-card-head"><span>HAPPY WITH IT?</span></div><h2>Put your draft live for real callers.</h2><p>{c.changes.length} change{c.changes.length === 1 ? '' : 's'} waiting. You can switch back to the previous version any time.</p><Button onClick={onGoLive} disabled={c.busy}><ArrowRight size={15} />Go live</Button></section>
          : <section className="summary-card golive-card"><div className="summary-card-head"><span>ALL LIVE</span></div><h2>Callers hear your latest version.</h2><p>Change what your agent knows or how it talks, then try it here first.</p><Button variant="secondary" onClick={() => onNavigate('conversations')}><MessageSquare size={15} />See conversations</Button></section>}
      </div>
    </div>
  </>;
}
