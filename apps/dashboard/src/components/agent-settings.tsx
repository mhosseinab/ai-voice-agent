import { useEffect, useRef, useState } from 'react';
import { BookOpen, Plus, Save, Trash2 } from 'lucide-react';
import { api } from '../hooks/use-session';
import { Button } from './ui/button';

interface BusinessDocument { title: string; text: string }
interface Configuration {
  revision: number;
  business_name: string;
  language: 'fa' | 'en';
  system_prompt: string;
  documents: BusinessDocument[];
}
interface ConfigurationView {
  configuration: Configuration;
  default_system_prompt: string;
  source: { name: string; sample_data: boolean; filename: string };
}

export function AgentSettings({ active, demo, onSaved, onSignIn }: {
  active: boolean; demo: boolean; onSaved: () => void; onSignIn: () => void;
}) {
  const [view, setView] = useState<ConfigurationView | null>(null);
  const [draft, setDraft] = useState<Configuration | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  const dirty = view && draft && JSON.stringify(view.configuration) !== JSON.stringify(draft);
  async function load() {
    setBusy(true); setError(''); setMessage('');
    try {
      if (demo) await api('/auth/demo', {});
      const result = await api<ConfigurationView>('/configuration');
      if (mounted.current) { setView(result); setDraft(result.configuration); }
    } catch (e) { if (mounted.current) setError(e instanceof Error ? e.message : 'Unable to load settings.'); }
    finally { if (mounted.current) setBusy(false); }
  }
  useEffect(() => { mounted.current = true; void load(); return () => { mounted.current = false; }; }, []);
  function update(patch: Partial<Configuration>) {
    setDraft(current => current ? { ...current, ...patch } : current); setMessage('');
  }
  function updateDocument(index: number, patch: Partial<BusinessDocument>) {
    if (draft) update({ documents: draft.documents.map((doc, i) => i === index ? { ...doc, ...patch } : doc) });
  }
  async function upload(files: File[]) {
    if (!draft || busy) return;
    setError(''); setBusy(true);
    try {
      if (files.some(file => !/\.(txt|md|json)$/i.test(file.name) || file.size > 60000)) {
        throw new Error('Choose UTF-8 .txt, .md or .json files up to 60 KB. Paste text from PDF or Word documents.');
      }
      const documents = await Promise.all(files.map(async file => ({ title: file.name, text: await file.text() })));
      if (documents.some(doc => !doc.text.trim() || doc.text.includes('\u0000') || doc.text.includes('\ufffd'))) {
        throw new Error('Each document must contain readable UTF-8 text.');
      }
      const combined = [...draft.documents, ...documents];
      if (combined.length > 8 || combined.reduce((n, doc) => n + doc.text.length, 0) > 10000) {
        throw new Error('Use up to 8 documents, totaling at most 10,000 characters.');
      }
      update({ documents: combined });
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to read documents.'); }
    finally { setBusy(false); }
  }
  async function save() {
    if (!draft || active || busy) return;
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await api<ConfigurationView>('/configuration', draft);
      setView(result); setDraft(result.configuration); setMessage('Saved. Your next conversation will use these settings.'); onSaved();
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to save settings.'); }
    finally { setBusy(false); }
  }
  const characters = draft?.documents.reduce((n, doc) => n + doc.text.length, 0) ?? 0;
  return <section className="card setup-card agent-settings">
    <div className="card-heading"><BookOpen size={18}/><h2>Business & agent</h2></div>
    <p className="card-description">Add your business knowledge, choose the spoken language, and tune how Cadence responds.</p>
    {error && <div className="notice" role="alert">{error}<Button type="button" variant="ghost" size="sm" onClick={onSignIn}>Sign in</Button><Button type="button" variant="ghost" size="sm" onClick={() => void load()}>Reload saved settings</Button></div>}
    {!draft && !error && <p role="status">Loading agent settings…</p>}
    {draft && <form className="agent-settings-form" onSubmit={event => { event.preventDefault(); void save(); }}>
      <fieldset disabled={busy || active}>
        <div className="agent-settings-pair">
          <label>Business name<input value={draft.business_name} maxLength={160} required dir="auto" onChange={event => update({ business_name: event.target.value })}/></label>
          <label>Conversation language<select value={draft.language} onChange={event => update({ language: event.target.value as Configuration['language'] })}><option value="fa">فارسی — Farsi</option><option value="en">English</option></select></label>
        </div>
        <p className="muted">Applies to the voice and business agent. Farsi uses GPT-Live; the Qwen streaming comparison supports English.</p>
        <div className="setup-divider"/>
        <div className="document-toolbar"><h3>Business documents</h3><span>{characters.toLocaleString()} / 10,000 characters</span></div>
        <p className="muted">Upload text, Markdown or JSON, or paste text below. For PDF and Word files, copy their text here. Saved documents replace the starter business facts.</p>
        <label className="document-upload">Upload documents<input type="file" multiple accept=".txt,.md,.json,text/plain,text/markdown,application/json" onChange={event => { const files = Array.from(event.target.files ?? []); event.target.value = ''; void upload(files); }}/></label>
        {draft.documents.map((doc, index) => <div className="business-document" key={index}>
          <div className="document-toolbar"><label>Document {index + 1} title<input aria-label={`Document ${index + 1} title`} value={doc.title} maxLength={160} required dir="auto" onChange={event => updateDocument(index, { title: event.target.value })}/></label><Button type="button" variant="ghost" size="sm" aria-label={`Remove document ${index + 1}`} onClick={() => update({ documents: draft.documents.filter((_, i) => i !== index) })}><Trash2 size={15}/>Remove</Button></div>
          <label htmlFor={`business-document-${index}`}>Document {index + 1} text</label><textarea id={`business-document-${index}`} value={doc.text} required maxLength={10000} rows={7} dir="auto" onChange={event => updateDocument(index, { text: event.target.value })}/>
        </div>)}
        <Button type="button" variant="secondary" size="sm" disabled={draft.documents.length >= 8} onClick={() => update({ documents: [...draft.documents, { title: '', text: '' }] })}><Plus size={15}/>Paste a document</Button>
        {!draft.documents.length && <div className="notice compact">No panel documents. The server business file will be used{view?.source.sample_data ? ' (fictional sample data)' : ''}.</div>}
        <div className="setup-divider"/>
        <div className="document-toolbar"><h3>System prompt</h3><Button type="button" variant="ghost" size="sm" onClick={() => update({ system_prompt: view?.default_system_prompt ?? draft.system_prompt })}>Reset prompt</Button></div>
        <label htmlFor="agent-system-prompt">Conversation instructions</label><textarea id="agent-system-prompt" value={draft.system_prompt} maxLength={3000} required rows={7} dir="auto" onChange={event => update({ system_prompt: event.target.value })}/>
        <p className="muted">Describe tone, role and response style. The selected language, business-tool rules and callback confirmation requirements remain in effect.</p>
      </fieldset>
      {active && <div className="notice compact">End the active conversation before editing and saving settings.</div>}
      <div className="document-toolbar"><Button type="submit" disabled={busy || active || !dirty || characters > 10000}><Save size={15}/>{busy ? 'Saving…' : 'Save agent settings'}</Button><span className="muted">{dirty ? 'Unsaved changes' : `Saved revision ${draft.revision}`}</span></div>
      {message && <p className="saved-settings" role="status">{message}</p>}
      {view && <p className="muted">Current source: {view.source.name} · {view.source.filename}{view.source.sample_data ? ' · Sample data' : ''}. Stored locally on this server; sent to your configured model when answering.</p>}
    </form>}
  </section>;
}
