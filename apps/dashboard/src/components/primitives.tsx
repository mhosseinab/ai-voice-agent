import { useEffect, useRef, type ReactNode } from 'react';
import { AudioLines, Check, Mic, Square, X } from 'lucide-react';
import { Button } from './ui/button';
import { cn } from '../lib/utils';
import type { Turn } from '../lib/types';

export function Brand({ small = false }: { small?: boolean }) {
  return <div className={cn('brand-mark', small && 'small')} aria-hidden="true"><span /><span /><span /><span /></div>;
}

export function Card({ title, icon, sub, right, children, className, count }: { title?: string; icon?: ReactNode; sub?: string; right?: ReactNode; children: ReactNode; className?: string; count?: number }) {
  return <section className={cn('card', className)}>
    {title && <div className="card-heading">{icon && <div className="heading-icon">{icon}</div>}<div className="card-title"><h2>{title}</h2>{sub && <p>{sub}</p>}</div>{count != null && <span className="count-badge">{count}</span>}{right && <div className="card-heading-right">{right}</div>}</div>}
    {children}
  </section>;
}

export function Badge({ tone = 'neutral', children }: { tone?: 'neutral' | 'green' | 'warm' | 'draft'; children: ReactNode }) {
  return <span className={cn('mini-badge', `badge-${tone}`)}>{children}</span>;
}

export function PageHeading({ eyebrow, title, description, children }: { eyebrow: string; title: string; description: string; children?: ReactNode }) {
  return <div className="page-heading"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{description}</p></div>{children && <div className="page-actions">{children}</div>}</div>;
}

export function Tiles<T extends string>({ label, options, value, onChange, disabled }: { label: string; options: [T, string, string?][]; value: T; onChange: (value: T) => void; disabled?: boolean }) {
  return <div className="tiles" role="radiogroup" aria-label={label}>
    {options.map(([id, name, detail]) => <button type="button" role="radio" aria-checked={value === id} key={id} disabled={disabled} className={cn('tile', value === id && 'selected')} onClick={() => onChange(id)}>
      <span className="tile-head"><strong dir="auto">{name}</strong>{value === id && <Check size={15} />}</span>
      {detail && <span className="tile-detail">{detail}</span>}
    </button>)}
  </div>;
}

export function Modal({ title, subtitle, children, onClose, wide }: { title: string; subtitle?: string; children: ReactNode; onClose: () => void; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog className={cn('modal', wide && 'modal-wide')} ref={ref} onCancel={event => { event.preventDefault(); onClose(); }} onClick={e => { if (e.target === ref.current) onClose(); }}>
    <div className="modal-title"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><Button variant="ghost" size="icon" aria-label="Close dialog" onClick={onClose}><X size={18} /></Button></div>{children}
  </dialog>;
}

export function TranscriptTurn({ turn, demo }: { turn: Turn; demo: boolean }) {
  const assistant = turn.role === 'assistant';
  const simulated = turn.simulated ?? demo;
  const allHeard = !simulated && turn.phrases.length > 0 && turn.phrases.every(p => p.status === 'heard');
  const playing = turn.phrases.some(p => p.status === 'playing');
  const state = !assistant || simulated ? null : turn.caption ? 'Live caption' : turn.interrupted ? 'Interrupted' : allHeard ? 'Heard' : playing ? 'Playing' : null;
  return <article className={cn('transcript-turn', assistant && 'assistant-turn')}>
    <div className={cn('speaker-icon', assistant ? 'speaker-agent' : 'speaker-user')}>{assistant ? <AudioLines size={16} /> : <Mic size={15} />}</div>
    <div className="turn-body">
      <div className="turn-label"><strong>{assistant ? 'Agent' : 'Caller'}</strong><span>{new Date(turn.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
        {state && <span className={cn('utterance-state', state === 'Interrupted' && 'interrupted', state === 'Heard' && 'heard')}>{state}</span>}</div>
      <p dir="auto">{turn.text || turn.phrases.map(p => p.text).join(' ') || <span className="thinking-dots">Preparing a reply<span>···</span></span>}</p>
      {turn.backchannel && <div className="phrase-detail">A short acknowledgment; the agent kept speaking.</div>}
      {!simulated && turn.interrupted && <div className="phrase-detail"><Square size={10} />{turn.phrases.some(p => p.status === 'heard') ? 'Only the part the caller heard is remembered.' : 'The caller interrupted before hearing this.'}</div>}
    </div>
  </article>;
}
