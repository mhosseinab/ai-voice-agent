import { useEffect, useState } from 'react';
import { Activity, ChevronDown, Code2, History, LockKeyhole, LogOut, Phone, Server, SlidersHorizontal, Volume2 } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Badge, Card, PageHeading } from '../components/primitives';
import { PhonePanel } from '../components/phone-panel';
import { api, type useSession } from '../hooks/use-session';
import type { ConsoleState } from '../hooks/use-console';
import { relativeDay } from '../lib/console';
import { readable } from '../lib/utils';

type Voice = ReturnType<typeof useSession>;

function SpeakerCheck({ voice, active }: { voice: Voice; active: boolean }) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [selected, setSelected] = useState('');
  const [message, setMessage] = useState('');
  const [testing, setTesting] = useState(false);
  const refresh = async () => {
    const all = await navigator.mediaDevices?.enumerateDevices?.() ?? [];
    setDevices(all.filter(d => d.kind === 'audiooutput' && d.deviceId && d.deviceId !== 'default'));
  };
  useEffect(() => { void refresh().catch(() => undefined); }, [active]);
  return <div className="card-body form-stack">
    <label>Speaker<select value={selected} onChange={async e => {
      const id = e.target.value;
      try { await voice.selectSpeaker(id); setSelected(id); setMessage('Speaker selected. Play a test sound to check it.'); }
      catch (error) { setMessage(error instanceof Error ? error.message : 'Unable to use this speaker.'); }
    }}><option value="">System default</option>{devices.map((d, i) => <option key={d.deviceId} value={d.deviceId}>{d.label || `Speaker ${i + 1}`}</option>)}</select></label>
    <div><Button variant="secondary" size="sm" disabled={testing} onClick={async () => {
      setTesting(true); setMessage('');
      try { await voice.testSpeaker(); await refresh(); setMessage('Test sound played. If you heard nothing, check the speaker, the browser’s sound setting and your volume.'); }
      catch (error) { setMessage(error instanceof Error ? error.message : 'Unable to play sound.'); }
      finally { setTesting(false); }
    }}>{testing ? 'Playing…' : 'Play a test sound'}</Button></div>
    {message && <p className="hint" role="status">{message}</p>}
  </div>;
}

export function Advanced({ voice, console: c, active, onSignIn, onMonitor, onSessionsChanged }: {
  voice: Voice; console: ConsoleState; active: boolean; onSignIn: () => void;
  onMonitor: (id: string, credential?: string) => Promise<void>; onSessionsChanged: () => void;
}) {
  const demo = (voice.session?.mode ?? voice.health?.mode) !== 'live';
  const components = voice.health?.components ?? {};
  const [confirmRestore, setConfirmRestore] = useState(false);
  const history = c.view?.history ?? [];
  const previous = history.find(h => h.revision < (c.live?.revision ?? 0));
  const signOut = async () => { await api('/auth/logout', {}).catch(() => undefined); await c.refresh(); };

  return <>
    <PageHeading eyebrow="ADVANCED SETTINGS" title="Under the hood." description="Technical settings for the people who run the system. Everyday changes belong in Knowledge and Agent." />
    <div className="advanced-grid">
      <Card title="Voice engine" icon={<SlidersHorizontal size={17} />} sub="Which speech technology runs conversations in the Voice lab.">
        <div className="card-body form-stack">
          {demo ? <p className="muted">This server runs in sample mode (typed text only). Set live mode on the server to use a voice engine.</p> : <>
            <label>Engine<select disabled={active || voice.busy} value={voice.voiceProvider} onChange={e => voice.selectVoiceProvider(e.target.value)}>{voice.health?.voice_profiles?.map(p => <option key={p.id} value={p.id}>{p.label}{p.ready ? '' : ' (not ready)'}</option>)}</select></label>
            {voice.profile?.models.length ? <label>Model<select disabled={active || voice.busy} value={voice.voiceModel} onChange={e => voice.setVoiceModel(e.target.value)}>{voice.profile.models.map(m => <option key={m}>{m}</option>)}</select></label> : null}
            <p className="hint">{voice.profile?.reason}</p>
            {c.view && <p className="hint">Reply timing on the pipeline engine: patient {c.view.reply_timing_seconds.patient} s, balanced {c.view.reply_timing_seconds.balanced} s, quick {c.view.reply_timing_seconds.quick} s of silence before replying.</p>}
          </>}
        </div>
      </Card>

      <Card title="Sound check" icon={<Volume2 size={17} />} sub="Pick the speaker the Voice lab plays through."><SpeakerCheck voice={voice} active={active} /></Card>

      <Card title="Versions" icon={<History size={17} />} sub="Every time you go live, the previous version is kept.">
        <div className="card-body form-stack">
          {history.length ? <ul className="version-list">{history.map(h => <li key={h.revision}><span>Version {h.revision}</span><span>{relativeDay(h.published_at)}</span>{h.revision === c.live?.revision && <Badge tone="green">Live</Badge>}</li>)}</ul> : <p className="muted">Nothing has gone live from this panel yet.</p>}
          {previous && (confirmRestore ? <div className="confirm-delete">Put version {previous.revision} back live?<Button size="sm" disabled={active || c.busy} onClick={async () => { if (await c.restorePrevious()) setConfirmRestore(false); }}>Switch back</Button><Button size="sm" variant="ghost" onClick={() => setConfirmRestore(false)}>Cancel</Button></div>
            : <div><Button variant="secondary" size="sm" disabled={active || c.busy} onClick={() => setConfirmRestore(true)}>Switch back to version {previous.revision}</Button></div>)}
          {active && <p className="hint">End the current conversation before switching versions.</p>}
        </div>
      </Card>

      <Card title="Operator access" icon={<LockKeyhole size={17} />} sub="Who can change this agent.">
        <div className="card-body form-stack">
          <p className="muted">{c.needsSignIn ? 'You are not signed in.' : demo ? 'Sample mode signs you in automatically on this computer.' : 'You are signed in on this browser.'}</p>
          <div className="row-actions"><Button variant="secondary" size="sm" onClick={onSignIn}><LockKeyhole size={14} />Sign in with a token</Button>{!c.needsSignIn && !demo && <Button variant="ghost" size="sm" onClick={() => void signOut()}><LogOut size={14} />Sign out</Button>}</div>
        </div>
      </Card>

      <div className="advanced-wide"><PhonePanel demo={demo} active={active} onSignIn={onSignIn} onSessions={onSessionsChanged} onMonitor={onMonitor} /></div>

      <Card title="System status" icon={<Server size={17} />} sub="Readiness reported by the server. Secrets never reach this page.">
        <div className="card-body">
          <div className="setup-pair"><span>Mode</span><strong>{voice.health?.mode === 'live' ? 'Live providers' : voice.health?.mode === 'demo' ? 'Sample mode' : 'Not connected'}</strong></div>
          <div className="setup-pair"><span>Conversations at once</span><strong>1</strong></div>
          <div className="setup-pair"><span>Audio storage</span><strong>Never stored</strong></div>
          {Object.entries(components).map(([key, value]) => <div className="provider-item" key={key}><span>{readable(key)}</span><code>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</code></div>)}
        </div>
      </Card>

      <Card title="Diagnostics" icon={<Activity size={17} />} sub="Raw evidence from the current or last Voice lab conversation.">
        <div className="card-body form-stack">
          {!voice.session ? <p className="muted">Start a conversation in the Voice lab to see its signals, actions and timings.</p> : <>
            <div className="setup-pair"><span>Perceived frustration (audio)</span><strong>{voice.decision?.status === 'available' && voice.decision.evidence === true && voice.decision.frustration_value != null ? `${voice.decision.frustration_value} / 100` : 'Unavailable'}</strong></div>
            <div className="setup-pair"><span>Response style</span><strong>{readable(voice.decision?.style ?? 'neutral_concise')}</strong></div>
            <details className="config-details"><summary><Code2 size={15} />Actions ({voice.tools.length})<ChevronDown size={15} /></summary><pre>{JSON.stringify(voice.tools, null, 2)}</pre></details>
            <details className="config-details"><summary><Code2 size={15} />Timings and cost<ChevronDown size={15} /></summary><pre>{JSON.stringify(voice.metrics, null, 2)}</pre></details>
            <details className="config-details"><summary><Code2 size={15} />Session configuration<ChevronDown size={15} /></summary><pre>{JSON.stringify(voice.session.config, null, 2)}</pre></details>
          </>}
        </div>
      </Card>
    </div>
    <p className="page-note"><Phone size={12} />Phone calls use the live version. Draft changes are only heard in the Voice lab.</p>
  </>;
}
