import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, Info, LoaderCircle, Phone, RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from '../hooks/use-session';
import { money } from '../lib/utils';
import { Button } from './ui/button';

interface PhoneConfig { enabled: boolean; allowed_numbers: string[]; number: string; estimated_minute_usd: number }
export function PhonePanel({ demo, active, onMonitor, onSignIn, onSessions }: { demo: boolean; active: boolean; onMonitor: (id: string, credential?: string) => Promise<void>; onSignIn: () => void; onSessions: () => void }) {
  const [config, setConfig] = useState<PhoneConfig | null>(null);
  const [selected, setSelected] = useState('');
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const attempt = useRef<{ id: string; to: string } | null>(null);
  const refresh = async () => {
    setLoading(true); setError('');
    try {
      if (demo) await api('/auth/demo', {}).catch(() => undefined);
      const result = await api<PhoneConfig>('/telephony/config'); setConfig(result);
      setSelected(previous => result.allowed_numbers.includes(previous) ? previous : result.allowed_numbers[0] ?? '');
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to read phone settings.'); }
    finally { setLoading(false); }
  };
  useEffect(() => { void refresh(); }, []); // Intentional one-time authorized configuration read.
  const dial = async () => {
    if (!config?.enabled || !selected || !consent || active || busy) return;
    setBusy(true); setError('');
    // Retrying this explicit operator action uses the same server idempotency key.
    if (attempt.current?.to !== selected) attempt.current = { id: crypto.randomUUID(), to: selected };
    try {
      const result = await api<{ session_id: string; credential: string; status?: string }>('/telephony/outbound', { to: selected, confirmed: true, request_id: attempt.current.id });
      await onMonitor(result.session_id, result.credential);
    } catch (e) { setError(e instanceof Error ? e.message : 'The provider call outcome could not be confirmed. Check provider status before another attempt.'); }
    finally { setBusy(false); }
  };
  return <div className="setup-grid">
    <section className="card setup-card phone-test-card"><div className="card-heading"><Phone size={18} /><h2>Controlled outbound test</h2><Button variant="ghost" size="icon" onClick={() => void refresh()} disabled={loading || busy} aria-label="Refresh phone configuration"><RefreshCw size={15} className={loading ? 'spin' : ''} /></Button></div>
      <p className="card-description">Call a test number from your server’s allowlist. The same conversation engine, tools, and interruption handling run on the phone.</p>
      {error && <div className="notice phone-notice" role="alert">{error}<Button variant="ghost" size="sm" onClick={onSignIn}>Sign in</Button></div>}
      {!loading && !config?.enabled && <div className="notice phone-notice"><Info size={17} /><div><strong>Phone transport is not enabled.</strong><p>Configure Twilio credentials, a verified phone number, an HTTPS public URL, and explicit allowed test numbers on the server, then enable live telephony.</p></div></div>}
      <form className="phone-form" onSubmit={e => { e.preventDefault(); void dial(); }}><label htmlFor="test-number">Allowed test number</label><select id="test-number" value={selected} onChange={e => { setSelected(e.target.value); setConsent(false); }} disabled={!config?.enabled || busy || active}><option value="" disabled>{loading ? 'Loading configuration…' : 'Select an allowed number'}</option>{config?.allowed_numbers.map(number => <option value={number} key={number}>{number}</option>)}</select>
        <div className="phone-charge"><span>Estimated provider rate</span><strong>{config ? `${money(config.estimated_minute_usd)} / min` : '—'}</strong></div>
        <label className="phone-consent"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} disabled={!config?.enabled || active || busy} /><span>I’m authorized to call this test number and want to place a real call now.</span></label>
        <Button type="submit" disabled={!config?.enabled || !selected || !consent || active || busy}>{busy ? <LoaderCircle size={16} className="spin" /> : <Phone size={16} />}Call test number<ArrowRight size={15} /></Button>
        {active && <p className="muted">End the active session before placing another call.</p>}
      </form>
    </section>
    <section className="card setup-card"><div className="card-heading"><ShieldCheck size={18} /><h2>Inbound & monitoring</h2></div><p className="card-description">Incoming calls use the same agent. Open an active phone session from Sessions to watch its transcript, signals, and verified actions.</p><div className="setup-pair"><span>Inbound number</span><strong>{config?.number || 'Not configured'}</strong></div><div className="setup-pair"><span>Webhook verification</span><strong>Twilio signatures</strong></div><div className="setup-pair"><span>Browser microphone</span><strong>Disabled for phone sessions</strong></div><div className="setup-pair"><span>Concurrent calls</span><strong>One admitted session</strong></div><Button variant="secondary" onClick={onSessions}>Open sessions<ArrowRight size={15} /></Button><div className="phone-features"><span><Check size={13} />Explicit call action</span><span><Check size={13} />Idempotent dial request</span><span><Check size={13} />Server-held credentials</span></div></section>
  </div>;
}
