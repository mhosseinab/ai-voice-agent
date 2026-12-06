import { useEffect, useState } from 'react';
import { ArrowRight, AudioLines, BookOpen, Check, ChevronRight, CircleHelp, Info, LoaderCircle, MessageSquare, Settings, SlidersHorizontal, WifiOff, X } from 'lucide-react';
import { Button } from './components/ui/button';
import { Brand, Modal } from './components/primitives';
import { useSession } from './hooks/use-session';
import { useConsole } from './hooks/use-console';
import { VoiceLab } from './pages/voice-lab';
import { Conversations } from './pages/conversations';
import { Knowledge } from './pages/knowledge';
import { Agent } from './pages/agent';
import { Advanced } from './pages/advanced';
import { addAnswer, ANSWERS_TITLE, fitsKnowledge, LANGUAGES } from './lib/console';
import { cn } from './lib/utils';

type Page = 'lab' | 'conversations' | 'knowledge' | 'agent' | 'advanced';
const TITLES: Record<Page, string> = { lab: 'Voice lab', conversations: 'Conversations', knowledge: 'Knowledge', agent: 'Agent', advanced: 'Advanced settings' };

export default function App() {
  const voice = useSession();
  const demo = (voice.session?.mode ?? voice.health?.mode) !== 'live';
  const c = useConsole(demo, voice.health != null);
  const [page, setPage] = useState<Page>(() => (location.hash.slice(1) as Page) in TITLES ? location.hash.slice(1) as Page : 'lab');
  const [modal, setModal] = useState<'login' | 'help' | 'golive' | null>(null);
  const [answer, setAnswer] = useState<{ question: string; answer: string; sessionIds: string[]; error?: string } | null>(null);
  const [variant, setVariant] = useState<'live' | 'draft'>('draft');
  const [toast, setToast] = useState('');
  const [token, setToken] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loginBusy, setLoginBusy] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const active = !!voice.session && !['idle', 'ended'].includes(voice.status);
  const labVariant = c.hasDraft ? variant : 'live';

  const go = (next: Page) => { setPage(next); history.replaceState(null, '', `#${next}`); window.scrollTo({ top: 0 }); };
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 5000); return () => clearTimeout(t); }, [toast]);
  useEffect(() => { if (c.needsSignIn && !demo && voice.health) setModal(m => m ?? 'login'); }, [c.needsSignIn, demo, voice.health]);

  const login = async () => {
    setLoginBusy(true); setLoginError('');
    try { await voice.login(token); setToken(''); setModal(null); await c.refresh(); }
    catch (e) { setLoginError(e instanceof Error ? e.message : 'Unable to sign in.'); }
    finally { setLoginBusy(false); }
  };
  const goLive = async () => { if (await c.publish()) { setModal(null); setToast('Your changes are live. Callers now hear the new version.'); void c.loadCalls(); } };
  const discard = async () => { if (await c.discard()) { setConfirmDiscard(false); setModal(null); setToast('Changes discarded. Callers hear the live version.'); } };
  const saveAnswer = async () => {
    if (!answer || !c.working) return;
    if (!answer.question.trim() || !answer.answer.trim()) return setAnswer({ ...answer, error: 'Write the question and the answer.' });
    const next = addAnswer(c.working, answer.question, answer.answer);
    const problem = fitsKnowledge(next);
    if (problem) return setAnswer({ ...answer, error: problem });
    c.edit(() => next, true);
    await c.flush();
    if (answer.sessionIds.length) await c.review(answer.sessionIds, true);
    setAnswer(null);
    setToast(`Added to “${ANSWERS_TITLE}”. Try it in the Voice lab, then go live.`);
  };
  const openAnswer = (question: string, sessionIds: string[]) => setAnswer({ question, answer: '', sessionIds });

  const live = c.live;
  const businessName = live && live.business_name !== 'Your business' ? live.business_name : c.view?.source.name ?? 'Your business';
  const needsReview = c.calls?.counts.needs_review ?? 0;
  const nav: [Page, string, typeof AudioLines][] = [['lab', 'Voice lab', AudioLines], ['conversations', 'Conversations', MessageSquare], ['knowledge', 'Knowledge', BookOpen], ['agent', 'Agent', SlidersHorizontal]];

  return <div className="app-shell">
    <aside className="sidebar">
      <a className="brand" href="#lab" onClick={e => { e.preventDefault(); go('lab'); }}><Brand /><span>cadence<span className="brand-dot">.</span></span></a>
      <div className="workspace-switch"><div className="workspace-avatar">{businessName.trim().charAt(0).toUpperCase() || 'C'}</div><div><strong dir="auto">{businessName}</strong><span>{live ? `${LANGUAGES[live.language]} · voice agent` : 'Voice agent'}</span></div></div>
      <span className="nav-label">WORKSPACE</span>
      <nav aria-label="Main navigation">
        {nav.map(([id, label, Icon]) => <button key={id} className={cn('nav-item', page === id && 'selected')} aria-current={page === id ? 'page' : undefined} onClick={() => go(id)}><Icon size={18} /><span>{label}</span>{id === 'conversations' && needsReview > 0 && <span className="nav-count" aria-label={`${needsReview} need a look`}>{needsReview}</span>}</button>)}
      </nav>
      <div className="sidebar-bottom">
        {c.hasDraft ? <div className="changes-card"><div><span className="draft-dot" /><strong>{c.changes.length} change{c.changes.length === 1 ? '' : 's'} not live</strong></div><p>{c.saveState === 'saving' ? 'Saving your draft…' : c.saveState === 'error' ? 'Your last change wasn’t saved.' : 'Callers still hear the previous version.'}</p><button className="sage-button" onClick={() => { setConfirmDiscard(false); setModal('golive'); }}>Review & go live</button></div>
          : live && <div className="live-line"><span className="status-dot" />Live · version {live.revision}</div>}
        <button className={cn('nav-item subtle', page === 'advanced' && 'selected')} onClick={() => go('advanced')}><Settings size={16} /><span>Advanced settings</span></button>
        <button className="operator" onClick={() => setModal('login')}><div className="operator-avatar">OP</div><div><strong>{c.needsSignIn ? 'Sign in' : 'Operator'}</strong><span>{c.needsSignIn ? 'Needed to make changes' : demo ? 'Sample mode on this computer' : 'Signed in'}</span></div></button>
      </div>
    </aside>

    <main className="main">
      <header className="topbar"><div className="breadcrumb"><span dir="auto">{businessName}</span><ChevronRight size={13} /><strong>{TITLES[page]}</strong></div>
        <div className="topbar-right"><span className={cn('environment-pill', voice.healthError && 'offline')}><span className="status-dot" />{voice.healthError ? 'Server offline' : demo ? 'Sample mode' : voice.ready ? 'Agent is live' : 'Setup needed'}</span><button className="icon-link" onClick={() => setModal('help')} aria-label="Help"><CircleHelp size={19} /></button></div></header>

      <div className="page-content">
        {voice.healthError && <div className="error-banner"><WifiOff size={18} /><div><strong>The Cadence server is offline.</strong><span>Start the server to use this console. Your work is saved on the server.</span></div><Button variant="ghost" size="sm" onClick={() => void voice.refreshHealth()}>Retry</Button></div>}
        {voice.error && <div className="error-banner" role="alert"><Info size={18} /><div>{voice.error}</div><button className="icon-link" onClick={voice.dismissError} aria-label="Dismiss"><X size={16} /></button></div>}
        {c.error && <div className="error-banner" role="alert"><Info size={18} /><div>{c.error}</div>{c.needsSignIn ? <Button variant="ghost" size="sm" onClick={() => setModal('login')}>Sign in</Button> : <Button variant="ghost" size="sm" onClick={() => void c.load()}>Reload</Button>}<button className="icon-link" onClick={c.dismissError} aria-label="Dismiss"><X size={16} /></button></div>}

        {page === 'lab' && <VoiceLab voice={voice} console={c} variant={labVariant} setVariant={setVariant} onNavigate={go} onGoLive={() => setModal('golive')} />}
        {page === 'conversations' && <Conversations console={c} onAddAnswer={openAnswer} onTryLab={() => go('lab')} onExport={id => voice.exportSession(id)} onWatch={async id => { await voice.monitor(id); go('lab'); }} />}
        {page === 'knowledge' && <Knowledge console={c} onAnswer={openAnswer} />}
        {page === 'agent' && <Agent console={c} engine={voice.voiceProvider === 'gpt_live' ? 'gpt_live' : 'pipeline'} onTry={() => { setVariant('draft'); go('lab'); }} onAdvanced={() => go('advanced')} />}
        {page === 'advanced' && <Advanced voice={voice} console={c} active={active} onSignIn={() => setModal('login')} onSessionsChanged={() => go('conversations')} onMonitor={async (id, credential) => { await voice.monitor(id, credential); go('lab'); }} />}
        <footer className="page-footer"><span><Brand small />Built for the back-and-forth.</span><span>{c.saveState === 'saving' ? 'Saving draft…' : c.saveState === 'saved' ? 'Draft saved' : ''}</span></footer>
      </div>
    </main>

    {toast && <div className="toast" role="status"><Check size={16} />{toast}<button className="icon-link" onClick={() => setToast('')} aria-label="Dismiss"><X size={14} /></button></div>}

    {modal === 'golive' && <Modal title="Review & go live" subtitle={c.hasDraft ? 'These changes will reach real callers.' : 'There is nothing waiting to go live.'} onClose={() => setModal(null)}>
      <div className="modal-body">
        {c.changes.length ? <ul className="change-list">{c.changes.map(change => <li key={change}><Check size={14} /><span dir="auto">{change}</span></li>)}</ul> : <p className="muted">All your changes are already live.</p>}
        {active && <div className="notice compact"><Info size={16} />End the current conversation before going live.</div>}
        <p className="hint">You can switch back to the previous version any time in Advanced settings.</p>
        <div className="modal-actions">
          {c.hasDraft && (confirmDiscard ? <span className="confirm-delete">Throw away these changes?<Button size="sm" variant="danger" disabled={c.busy} onClick={() => void discard()}>Discard</Button><Button size="sm" variant="ghost" onClick={() => setConfirmDiscard(false)}>Keep</Button></span>
            : <Button variant="ghost" onClick={() => setConfirmDiscard(true)}>Discard changes</Button>)}
          <span className="spacer" />
          {c.hasDraft && <Button variant="secondary" onClick={() => { setModal(null); setVariant('draft'); go('lab'); }}>Try them first</Button>}
          {c.hasDraft && <Button disabled={active || c.busy || c.saveState === 'saving'} onClick={() => void goLive()}>{c.busy ? <LoaderCircle size={15} className="spin" /> : <ArrowRight size={15} />}Go live</Button>}
        </div>
      </div>
    </Modal>}

    {answer && <Modal title="Teach your agent an answer" subtitle="It goes into your draft. Try it in the Voice lab, then go live." onClose={() => setAnswer(null)}>
      <form className="modal-body doc-editor" onSubmit={e => { e.preventDefault(); void saveAnswer(); }}>
        <label>When a caller asks<input dir="auto" value={answer.question} maxLength={300} onChange={e => setAnswer({ ...answer, question: e.target.value, error: undefined })} /></label>
        <label>Your agent should know<textarea dir="auto" autoFocus rows={5} maxLength={2000} placeholder="Write the answer in plain words." value={answer.answer} onChange={e => setAnswer({ ...answer, answer: e.target.value, error: undefined })} /></label>
        {answer.error && <p className="form-error" role="alert">{answer.error}</p>}
        <div className="modal-actions"><span className="spacer" /><Button type="button" variant="ghost" onClick={() => setAnswer(null)}>Cancel</Button><Button type="submit" disabled={c.saveState === 'saving'}>Add the answer</Button></div>
      </form>
    </Modal>}

    {modal === 'login' && <Modal title="Operator sign in" subtitle="Use the operator token configured on the server. It is checked by the server and never stored in this page." onClose={() => setModal(null)}>
      <form className="login-form" onSubmit={e => { e.preventDefault(); void login(); }}>
        <label htmlFor="operator-token">Operator token</label><input id="operator-token" type="password" autoComplete="current-password" value={token} onChange={e => setToken(e.target.value)} placeholder="Paste your token" />
        {loginError && <p className="form-error">{loginError}</p>}
        <Button type="submit" disabled={!token || loginBusy}>{loginBusy ? <LoaderCircle size={15} className="spin" /> : null}Sign in</Button>
        <p>{demo ? 'On this computer, sample mode signs you in automatically.' : 'Ask whoever set up the server for the token.'}</p>
      </form>
    </Modal>}

    {modal === 'help' && <Modal title="How Cadence works" subtitle="A voice agent that answers your callers from what you teach it." onClose={() => setModal(null)}>
      <div className="help-content">
        <div><span className="help-step">1</span><div><h3>Teach it</h3><p>In Knowledge, add your opening hours and documents like a price list or FAQ. In Agent, choose its language, manner and voice.</p></div></div>
        <div><span className="help-step">2</span><div><h3>Try it</h3><p>Your changes stay in a draft. In the Voice lab, talk to the draft before any caller hears it.</p></div></div>
        <div><span className="help-step">3</span><div><h3>Go live and improve</h3><p>Go live when you are happy. Conversations shows what callers asked — add answers to anything your agent didn’t know.</p></div></div>
        <div className="notice compact"><Info size={16} />Audio is never stored. Callbacks are only saved after the caller hears the details read back and says yes.</div>
      </div>
    </Modal>}
  </div>;
}
