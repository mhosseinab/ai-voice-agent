import { useRef, useState } from 'react';
import { AlertCircle, ChevronRight, FileText, Home, LoaderCircle, Lock, Pencil, Plus, Trash2, Upload } from 'lucide-react';
import { Button } from '../components/ui/button';
import { Badge, Card, Modal, PageHeading } from '../components/primitives';
import type { ConsoleState } from '../hooks/use-console';
import { characters, documentState, fitsKnowledge, knowledgeChecks, MAX_CHARACTERS, MAX_DOCUMENTS, relativeDay, roomLeft, type AgentConfig, type BusinessDocument } from '../lib/console';
import { cn } from '../lib/utils';

async function readUpload(file: File): Promise<{ title: string; text: string }> {
  const response = await fetch('/knowledge/extract', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name) }, body: file });
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof value.detail === 'string' ? value.detail : `The file could not be read (${response.status}).`);
  return value;
}

function InlineField({ label, value, placeholder, onSave, multiline }: { label: string; value: string; placeholder: string; onSave: (v: string) => void; multiline?: boolean }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  if (!editing) return <div className="basics-row"><span>{label}</span><strong dir="auto" className={cn(!value && 'placeholder')}>{value || placeholder}</strong><button className="icon-link" aria-label={`Edit ${label.toLowerCase()}`} onClick={() => { setText(value); setEditing(true); }}><Pencil size={15} /></button></div>;
  const save = () => { onSave(text.trim()); setEditing(false); };
  return <form className="basics-row editing" onSubmit={e => { e.preventDefault(); save(); }}><span>{label}</span>
    {multiline ? <textarea autoFocus dir="auto" value={text} maxLength={300} rows={2} placeholder={placeholder} onChange={e => setText(e.target.value)} aria-label={label} />
      : <input autoFocus dir="auto" value={text} maxLength={160} placeholder={placeholder} onChange={e => setText(e.target.value)} aria-label={label} required />}
    <div className="inline-actions"><Button type="button" variant="ghost" size="sm" onClick={() => setEditing(false)}>Cancel</Button><Button type="submit" size="sm">Save</Button></div></form>;
}

interface Editing { index: number | null; title: string; text: string }

export function Knowledge({ console: c, onAnswer }: { console: ConsoleState; onAnswer: (question: string, sessionIds: string[]) => void }) {
  const config = c.working;
  const [editing, setEditing] = useState<Editing | null>(null);
  const [editorError, setEditorError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  if (!config || !c.live) return <div className="empty-state"><LoaderCircle className="spin" size={24} /><p>{c.needsSignIn ? 'Sign in to see what your agent knows.' : 'Loading…'}</p></div>;
  const live = c.live;
  const used = characters(config.documents);
  const checks = knowledgeChecks(config);
  const questions = c.calls?.unanswered_questions ?? [];
  const sample = !config.documents.length && !config.opening_hours && c.view?.source.sample_data;

  const apply = (next: AgentConfig) => { const problem = fitsKnowledge(next); if (problem) return problem; c.edit(() => next, true); return null; };
  const upload = async (files: File[]) => {
    setUploadError(''); setUploading(true);
    try {
      let next = config;
      for (const file of files) {
        const doc = await readUpload(file);
        let title = doc.title, n = 2;
        while (next.documents.some(d => d.title === title)) title = `${doc.title} (${n++})`;
        next = { ...next, documents: [...next.documents, { title, text: doc.text }] };
        const problem = fitsKnowledge(next);
        if (problem) throw new Error(`“${file.name}” ${problem.startsWith('That') ? 'is too long for the space left. Shorten it, or remove another document first.' : problem}`);
      }
      c.edit(() => next, true);
    } catch (e) { setUploadError(e instanceof Error ? e.message : 'The file could not be read.'); }
    finally { setUploading(false); }
  };
  const saveDocument = () => {
    if (!editing) return;
    const title = editing.title.trim(), text = editing.text.trim();
    if (!title || !text) return setEditorError('Give the document a name and some text.');
    if (config.documents.some((d, i) => i !== editing.index && d.title.trim().toLowerCase() === title.toLowerCase())) return setEditorError('Another document already has this name.');
    const doc: BusinessDocument = { title, text };
    const documents = editing.index == null ? [...config.documents, doc] : config.documents.map((d, i) => i === editing.index ? { ...d, ...doc } : d);
    const problem = apply({ ...config, documents });
    if (problem) return setEditorError(problem);
    setEditing(null);
  };
  const remove = () => {
    if (editing?.index == null) return;
    c.edit(current => ({ ...current, documents: current.documents.filter((_, i) => i !== editing.index) }), true);
    setEditing(null); setConfirmDelete(false);
  };
  const editorRoom = editing ? MAX_CHARACTERS - (used - (editing.index == null ? 0 : config.documents[editing.index].text.length)) : 0;

  return <>
    <PageHeading eyebrow="KNOWLEDGE" title="What your agent knows." description="Your agent answers only from what’s here. If something is missing, it offers a callback instead of guessing.">
      <Button onClick={() => { setEditorError(''); setEditing({ index: null, title: '', text: '' }); }} disabled={config.documents.length >= MAX_DOCUMENTS}><Plus size={15} />Add a document</Button>
    </PageHeading>
    {sample && <div className="error-banner sample-banner"><AlertCircle size={18} /><div><strong>Your agent is using example information for a made-up business.</strong><span>Add your own business name, hours or a document to replace it.</span></div></div>}

    <div className="knowledge-grid">
      <div className="primary-column">
        <Card title="The basics" sub="Short facts callers ask about most." icon={<Home size={17} />}>
          <div className="basics">
            <InlineField label="Business name" value={config.business_name === 'Your business' ? '' : config.business_name} placeholder="Add your business name" onSave={v => c.edit(cur => ({ ...cur, business_name: v || 'Your business' }), true)} />
            <InlineField label="Opening hours" value={config.opening_hours} placeholder="For example: Mon–Fri 9:00–17:00, closed weekends" multiline onSave={v => c.edit(cur => ({ ...cur, opening_hours: v }), true)} />
            <div className="basics-row"><span>A callback needs</span><strong>Name, phone or email, and what it’s about</strong><span className="icon-link" title="Always required, for your callers’ safety"><Lock size={14} /></span></div>
          </div>
        </Card>

        <Card title="Documents" sub="Price lists, FAQs, policies — anything you’d tell a new receptionist." icon={<FileText size={17} />}>
          <div className="doc-list">
            {config.documents.map((doc, index) => {
              const state = documentState(live, doc);
              return <button key={`${doc.title}-${index}`} className="doc-row" onClick={() => { setEditorError(''); setConfirmDelete(false); setEditing({ index, title: doc.title, text: doc.text }); }}>
                <span className="session-row-icon"><FileText size={16} /></span>
                <span className="call-row-text"><strong dir="auto">{doc.title}</strong><span>{doc.updated_at ? `Updated ${relativeDay(doc.updated_at).toLowerCase()}` : 'Live'} · {doc.text.length.toLocaleString()} characters</span></span>
                {state !== 'live' && <Badge tone="draft">{state === 'new' ? 'New · not live yet' : 'Edited · not live yet'}</Badge>}<ChevronRight size={15} className="chev" />
              </button>;
            })}
            {live.documents.filter(d => !config.documents.some(x => x.title === d.title)).map(d => <div key={`removed-${d.title}`} className="doc-row removed"><span className="session-row-icon"><Trash2 size={15} /></span><span className="call-row-text"><strong dir="auto">{d.title}</strong><span>Removed · callers still hear it until you go live</span></span></div>)}
            <div className={cn('dropzone', dragging && 'dragging')} role="button" tabIndex={0} onClick={() => fileInput.current?.click()} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') fileInput.current?.click(); }}
              onDragOver={e => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); void upload(Array.from(e.dataTransfer.files)); }}>
              {uploading ? <LoaderCircle size={20} className="spin" /> : <Upload size={20} />}
              <strong>{uploading ? 'Reading your file…' : 'Drop a Word, PDF or text file here'}</strong>
              <span>or click to choose · you can check and edit the text afterwards</span>
              <input ref={fileInput} type="file" hidden multiple accept=".docx,.pdf,.txt,.md,.json,.csv" onChange={e => { const files = Array.from(e.target.files ?? []); e.target.value = ''; void upload(files); }} />
            </div>
            {uploadError && <p className="form-error" role="alert">{uploadError}</p>}
            <div className="room"><div><span>Room for more</span><strong>{roomLeft(used)}</strong></div><div className="timing-track"><span style={{ width: `${Math.min(100, (used / MAX_CHARACTERS) * 100)}%` }} /></div></div>
          </div>
        </Card>
      </div>

      <div className="insights-column">
        <Card title="Needs a look" icon={<AlertCircle size={17} />} right={checks.length + questions.length ? <Badge tone="warm">{checks.length + questions.length}</Badge> : undefined}>
          <div className="needs-list">
            {!checks.length && !questions.length && <p className="muted">Nothing right now. Questions your agent couldn’t answer will show up here.</p>}
            {checks.map(check => <div className="check" key={check.id}><strong>{check.title}</strong><span>{check.detail}</span></div>)}
            {questions.length > 0 && <span className="field-label">Callers asked, your agent didn’t know</span>}
            {questions.map(q => <div className="question" key={q.question}><div><span dir="auto">{q.question}</span><small>{q.calls} call{q.calls === 1 ? '' : 's'}</small></div><button className="text-link strong" onClick={() => onAnswer(q.question, q.session_ids)}>Answer</button></div>)}
          </div>
        </Card>
        <section className="summary-card tip-card"><div className="summary-card-head"><span>TIP</span></div><p>Write like you’d brief a new colleague. Short, plain sentences work best on the phone.</p></section>
      </div>
    </div>

    {editing && <Modal wide title={editing.index == null ? 'Add a document' : 'Edit document'} subtitle="Plain text works best. Changes stay in your draft until you go live." onClose={() => setEditing(null)}>
      <form className="doc-editor" onSubmit={e => { e.preventDefault(); saveDocument(); }}>
        <label>Name<input value={editing.title} maxLength={160} dir="auto" placeholder="For example: Prices" onChange={e => setEditing({ ...editing, title: e.target.value })} autoFocus /></label>
        <label>Text<textarea value={editing.text} rows={14} dir="auto" maxLength={MAX_CHARACTERS} placeholder="Write or paste the information here." onChange={e => setEditing({ ...editing, text: e.target.value })} /></label>
        <span className={cn('hint', editing.text.length > editorRoom && 'form-error')}>{editing.text.length > editorRoom ? 'This is longer than the space left. Shorten it or remove another document.' : `Room left: ${roomLeft(MAX_CHARACTERS - editorRoom + editing.text.length)}`}</span>
        {editorError && <p className="form-error" role="alert">{editorError}</p>}
        <div className="modal-actions">
          {editing.index != null && (confirmDelete ? <span className="confirm-delete">Remove this document?<Button type="button" variant="danger" size="sm" onClick={remove}>Remove</Button><Button type="button" variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>Keep</Button></span>
            : <Button type="button" variant="ghost" onClick={() => setConfirmDelete(true)}><Trash2 size={15} />Remove</Button>)}
          <span className="spacer" />
          {editing.index == null && <Button type="button" variant="secondary" onClick={() => { setEditing(null); fileInput.current?.click(); }}><Upload size={15} />Upload a file instead</Button>}
          <Button type="submit">Save</Button>
        </div>
      </form>
    </Modal>}
  </>;
}
