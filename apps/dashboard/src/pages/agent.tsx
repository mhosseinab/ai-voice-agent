import { useEffect, useState } from 'react';
import { AudioLines, Check, LoaderCircle, Settings, ShieldCheck } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Card, PageHeading, Tiles } from '../components/primitives';
import type { ConsoleState } from '../hooks/use-console';
import { MANNERS, TIMINGS, titleCase, type Manner, type ReplyTiming } from '../lib/console';
import { cn } from '../lib/utils';

export function Agent({ console: c, engine, onTry, onAdvanced }: { console: ConsoleState; engine: 'gpt_live' | 'pipeline'; onTry: () => void; onAdvanced: () => void }) {
  const config = c.working;
  const [prompt, setPrompt] = useState(config?.system_prompt ?? '');
  useEffect(() => { if (config && document.activeElement?.id !== 'agent-instructions') setPrompt(config.system_prompt); }, [config?.system_prompt]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!config || !c.view) return <div className="empty-state"><LoaderCircle className="spin" size={24} /><p>{c.needsSignIn ? 'Sign in to change how your agent talks.' : 'Loading…'}</p></div>;
  const view = c.view;
  const setPromptText = (text: string) => { setPrompt(text); if (text.trim()) c.edit(cur => ({ ...cur, system_prompt: text })); };

  return <>
    <PageHeading eyebrow="AGENT" title="How your agent sounds." description="Pick a voice and a manner. Try every change in the Voice lab before it goes live.">
      <Button variant="secondary" onClick={onTry}><AudioLines size={15} />Try in Voice lab</Button>
    </PageHeading>
    <div className="knowledge-grid">
      <div className="primary-column">
        <Card title="Language"><div className="card-body"><Tiles label="Language" value={config.language} onChange={v => c.edit(cur => ({ ...cur, language: v }), true)} options={[['fa', 'فارسی · Farsi'], ['en', 'English']]} />
          {config.language === 'fa' && engine === 'pipeline' && <p className="hint warn">Farsi needs the GPT-Live voice engine. Switch it in Advanced settings.</p>}</div></Card>
        <Card title="Manner" sub="How much it says on each turn."><div className="card-body"><Tiles<Manner> label="Manner" value={config.manner} onChange={v => c.edit(cur => ({ ...cur, manner: v }), true)} options={(Object.keys(MANNERS) as Manner[]).map(id => [id, MANNERS[id][0], MANNERS[id][1]])} /></div></Card>
        <Card title="When it replies" sub="If callers get cut off, choose Patient. If it feels slow, choose Quick."><div className="card-body"><Tiles<ReplyTiming> label="When it replies" value={config.reply_timing} onChange={v => c.edit(cur => ({ ...cur, reply_timing: v }), true)} options={(Object.keys(TIMINGS) as ReplyTiming[]).map(id => [id, TIMINGS[id][0], TIMINGS[id][1]])} />
          {engine === 'gpt_live' && <p className="hint">Your current voice engine decides its own timing, so this choice takes effect only with the pipeline engine.</p>}</div></Card>
        <Card title="Anything else it should know?" sub="Plain sentences, like a note to a colleague.">
          <div className="card-body"><textarea id="agent-instructions" className="note-field" dir="auto" rows={5} maxLength={3000} value={prompt} onChange={e => setPromptText(e.target.value)} onBlur={() => { if (!prompt.trim()) setPrompt(config.system_prompt); }} aria-label="Extra instructions" />
            <div className="field-foot"><span className={cn('hint', !prompt.trim() && 'form-error')}>{prompt.trim() ? `${prompt.length.toLocaleString()} / 3,000` : 'This can’t be empty.'}</span>{prompt !== view.default_system_prompt && <Button variant="ghost" size="sm" onClick={() => setPromptText(view.default_system_prompt)}>Use the suggested text</Button>}</div></div>
        </Card>
      </div>
      <div className="insights-column">
        <Card title="Voice" icon={<AudioLines size={17} />}>
          <div className="card-body voice-list" role="radiogroup" aria-label="Voice">
            {view.voices.map(id => <button key={id} role="radio" aria-checked={config.voice === id} className={cn('voice-option', config.voice === id && 'selected')} onClick={() => c.edit(cur => ({ ...cur, voice: id }), true)}>
              <span className="voice-dot">{config.voice === id && <Check size={13} />}</span><strong>{titleCase(id)}</strong></button>)}
            <p className="hint">{engine === 'gpt_live' ? 'Start a conversation in the Voice lab to hear it.' : 'Voice choice applies to the GPT-Live engine. The pipeline engine uses a voice matched to your language.'}</p>
          </div>
        </Card>
        <section className="summary-card always-on"><div className="summary-card-head"><ShieldCheck size={16} /><span>ALWAYS ON</span></div>
          {['Reads callback details back and waits for a clear “yes”', 'Only answers from your Knowledge', 'Never keeps recordings of callers', 'Handles one call at a time'].map(t => <p key={t}><Check size={14} />{t}</p>)}
        </section>
        <button className="text-link advanced-link" onClick={onAdvanced}><Settings size={14} />Technical settings live in Advanced settings</button>
      </div>
    </div>
  </>;
}
