import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, ArrowDownToLine, ArrowRight, AudioLines, Check, LoaderCircle, MessageSquare, Phone, Plus, RefreshCw, Sparkles, Undo2 } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Badge, Card, PageHeading, TranscriptTurn } from '../components/primitives';
import { api } from '../hooks/use-session';
import type { ConsoleState } from '../hooks/use-console';
import { callLength, conversationTitle, cost, OUTCOMES, relativeDay, seconds, type Conversation } from '../lib/console';
import { emptyState, reduceEvent, type ConversationState } from '../lib/session-state';
import type { VoiceEvent } from '../lib/types';
import { cn } from '../lib/utils';

type Tab = 'review' | 'all' | 'callbacks';
interface Detail { state: ConversationState; error?: string }

export function Conversations({ console: c, onAddAnswer, onWatch, onExport, onTryLab }: {
  console: ConsoleState; onAddAnswer: (question: string, sessionIds: string[]) => void;
  onWatch: (id: string) => Promise<void>; onExport: (id: string) => Promise<void>; onTryLab: () => void;
}) {
  const counts = c.calls?.counts ?? { needs_review: 0, all: 0, callbacks: 0 };
  const [tab, setTab] = useState<Tab>(counts.needs_review ? 'review' : 'all');
  const [selected, setSelected] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, Detail>>({});
  const [summaryBusy, setSummaryBusy] = useState(false);
  const [summaryError, setSummaryError] = useState('');
  const all = c.calls?.conversations ?? [];
  const list = useMemo(() => all.filter(call => tab === 'all' ? true : tab === 'callbacks' ? call.callbacks > 0 : call.needs_review), [all, tab]);
  const call = list.find(item => item.session_id === selected) ?? list[0] ?? null;

  useEffect(() => { void c.loadCalls(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const chosen = useRef(false);
  // Open on "Needs a look" only when there is something to look at; never jump tabs later.
  useEffect(() => { if (c.calls && !chosen.current) { chosen.current = true; setTab(c.calls.counts.needs_review ? 'review' : 'all'); } }, [c.calls]);
  useEffect(() => {
    if (!call || details[call.session_id]?.state.eventCount && call.status === 'ended') return;
    let cancelled = false;
    (async () => {
      try {
        const data = await api<{ events: VoiceEvent[] }>(`/sessions/${call.session_id}/export`);
        let state = emptyState();
        for (const event of data.events) state = reduceEvent(state, { ...event, protocol_version: 1 });
        if (!cancelled) setDetails(d => ({ ...d, [call.session_id]: { state } }));
      } catch (e) { if (!cancelled) setDetails(d => ({ ...d, [call.session_id]: { state: emptyState(), error: e instanceof Error ? e.message : 'Unable to load this conversation.' } })); }
    })();
    return () => { cancelled = true; };
  }, [call?.session_id, call?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const summarize = async (target: Conversation) => {
    setSummaryBusy(true); setSummaryError('');
    try { await api(`/sessions/${target.session_id}/summary`, {}); await c.loadCalls(); }
    catch (e) { setSummaryError(e instanceof Error ? e.message : 'Unable to write a summary.'); }
    finally { setSummaryBusy(false); }
  };

  const detail = call ? details[call.session_id] : undefined;
  const turns = detail?.state.turns.filter(t => !t.backchannel) ?? [];
  const demo = call?.mode === 'demo';
  const tabs: [Tab, string, number][] = [['review', 'Needs a look', counts.needs_review], ['all', 'All calls', counts.all], ['callbacks', 'Callbacks', counts.callbacks]];
  const fine = counts.all - counts.needs_review;

  return <>
    <PageHeading eyebrow="CONVERSATIONS" title="What callers asked." description="Every conversation your agent handled. Start with the ones that need a look — each is a chance to teach it something.">
      <Button variant="secondary" onClick={() => void c.loadCalls()} disabled={c.callsBusy}><RefreshCw size={15} className={c.callsBusy ? 'spin' : ''} />Refresh</Button>
    </PageHeading>
    <div className="tabs" role="tablist">{tabs.map(([id, label, n]) => <button key={id} role="tab" aria-selected={tab === id} className={cn('tab', tab === id && 'selected')} onClick={() => { chosen.current = true; setTab(id); setSelected(null); }}>{label}<span className={cn('tab-count', id === 'review' && n > 0 && 'warm')}>{n}</span></button>)}</div>

    {!c.calls && c.callsBusy ? <div className="empty-state"><LoaderCircle className="spin" size={24} /><p>Loading conversations…</p></div>
      : !all.length ? <Card><div className="empty-state"><div className="empty-icon"><MessageSquare size={24} /></div><h3>No conversations yet.</h3><p>Conversations from the Voice lab and phone calls appear here.</p><Button variant="secondary" onClick={onTryLab}>Open Voice lab <ArrowRight size={14} /></Button></div></Card>
      : <div className="conversations-grid">
        <Card className="call-list">
          {!list.length ? <div className="empty-state"><div className="empty-icon"><Check size={22} /></div><h3>{tab === 'review' ? 'Nothing needs a look.' : 'No callbacks yet.'}</h3><p>{tab === 'review' ? 'Your agent handled every recent call without trouble.' : 'Callback requests that callers confirm appear here.'}</p></div>
            : list.map(item => {
              const [label, tone] = OUTCOMES[item.outcome];
              return <button key={item.session_id} className={cn('call-row', call?.session_id === item.session_id && 'selected')} onClick={() => setSelected(item.session_id)}>
                <span className="session-row-icon">{item.transport === 'phone' ? <Phone size={16} /> : <AudioLines size={16} />}</span>
                <span className="call-row-text"><strong dir="auto">{conversationTitle(item)}</strong><span>{relativeDay(item.created_at)} · {callLength(item.created_at, item.ended_at)}{item.mode === 'live' ? ` · ${cost(item.total_cost_usd)}` : ''}</span>
                  <span className="call-row-badges"><Badge tone={tone}>{label}</Badge>{item.configuration_variant === 'draft' && <Badge tone="draft">Draft test</Badge>}{item.mode === 'demo' && <Badge>Sample</Badge>}{item.resolved && <Badge>Handled</Badge>}</span></span>
              </button>;
            })}
          {tab === 'review' && fine > 0 && <button className="call-more" onClick={() => setTab('all')}>{fine} more call{fine === 1 ? '' : 's'} went fine <ArrowRight size={13} /></button>}
        </Card>

        {call && <Card className="call-detail">
          <div className="call-detail-head"><div><h2 dir="auto">{conversationTitle(call)}</h2><span>{relativeDay(call.created_at)} · {callLength(call.created_at, call.ended_at)}{call.language ? ` · ${call.language === 'fa' ? 'Farsi' : 'English'}` : ''}{call.reply_ms != null ? ` · Reply speed ${seconds(call.reply_ms)}` : ''}{call.mode === 'live' ? ` · Cost ${cost(call.total_cost_usd)}` : ''}</span></div>
            {call.status === 'active' && call.transport === 'phone' ? <Button variant="secondary" onClick={() => void onWatch(call.session_id)}><Phone size={15} />Watch live</Button>
              : <Button variant="secondary" onClick={() => void onExport(call.session_id)}><ArrowDownToLine size={15} />Download</Button>}
          </div>
          <div className="call-detail-body">
            <div className="in-short"><span className="field-label">In short</span>
              {call.summary ? <p dir="auto">{call.summary.outcome ? `${call.summary.customer_request} ${call.summary.outcome}` : call.summary.customer_request}</p>
                : call.status === 'active' ? <p>This conversation is still going.</p>
                : <div className="in-short-empty"><p>{call.caller_turns ? 'No summary yet.' : 'Nothing was said in this conversation.'}</p>{call.caller_turns > 0 && <Button variant="secondary" size="sm" onClick={() => void summarize(call)} disabled={summaryBusy}>{summaryBusy ? <LoaderCircle size={14} className="spin" /> : <Sparkles size={14} />}Write a summary</Button>}</div>}
              {summaryError && <p className="form-error">{summaryError}</p>}
              {call.mode === 'live' && !call.summary && call.caller_turns > 0 && <p className="hint">Summaries use your AI provider and add a small cost.</p>}
            </div>
            {call.callback_requests.length > 0 && <div className="did-list"><span className="field-label">What it did</span>{call.callback_requests.map(cb => <p key={cb.request_id}><Check size={14} />Booked a callback for <strong dir="auto">{cb.name}</strong> ({cb.contact}) about “<span dir="auto">{cb.reason}</span>”.</p>)}</div>}
            <div className="call-transcript">
              {detail?.error ? <p className="form-error">{detail.error}</p> : !detail ? <p className="muted"><LoaderCircle size={14} className="spin" /> Loading…</p>
                : turns.length ? turns.map(t => <TranscriptTurn key={t.id} turn={t} demo={demo} />) : <p className="muted">No words were exchanged.</p>}
            </div>
            {call.failed_actions > 0 && <div className="attention"><AlertCircle size={18} /><div><strong>An action didn’t finish.</strong><span>Your agent tried something that failed, such as saving a callback. Check the download for details.</span></div></div>}
            {call.unanswered.map(question => <div className="attention" key={question}><AlertCircle size={18} /><div><strong>Your agent didn’t know: <span dir="auto">“{question}”</span></strong><span>Add the answer once and it will know next time.</span></div>
              {!call.resolved && <><Button variant="ghost" onClick={() => void c.review([call.session_id], true)}>Not needed</Button><Button onClick={() => onAddAnswer(question, [call.session_id])}><Plus size={15} />Add the answer</Button></>}</div>)}
            {call.resolved && <div className="resolved-row"><Check size={14} />Marked as handled<button className="text-link" onClick={() => void c.review([call.session_id], false)}><Undo2 size={12} />Undo</button></div>}
          </div>
        </Card>}
      </div>}
  </>;
}
