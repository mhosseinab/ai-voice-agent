// Plain-language helpers for the operator console. Pure functions only, so they are unit-tested.

export type Manner = 'brief' | 'friendly' | 'detailed';
export type ReplyTiming = 'patient' | 'balanced' | 'quick';
export interface BusinessDocument { title: string; text: string; updated_at?: string | null }
export interface AgentConfig {
  revision: number;
  business_name: string;
  opening_hours: string;
  language: 'fa' | 'en';
  manner: Manner;
  reply_timing: ReplyTiming;
  voice: string;
  system_prompt: string;
  documents: BusinessDocument[];
}
export interface ConfigView {
  configuration: AgentConfig;
  draft: AgentConfig | null;
  draft_updated_at: string | null;
  default_system_prompt: string;
  voices: string[];
  reply_timing_seconds: Record<ReplyTiming, number>;
  history: { revision: number; published_at: string }[];
  active_session: boolean;
  source: { name: string; sample_data: boolean; filename: string };
}
export interface CallbackRequest { name?: string; contact?: string; reason?: string; request_id?: string }
export interface Conversation {
  session_id: string; created_at: string; ended_at: string | null; ended_reason: string | null;
  status: 'active' | 'ended'; transport: 'browser' | 'phone'; mode: 'demo' | 'live';
  first_question: string; caller_turns: number; callbacks: number; callback_requests: CallbackRequest[];
  unanswered: string[]; failed_actions: number;
  outcome: 'active' | 'callback' | 'unanswered' | 'problem' | 'empty' | 'answered';
  needs_review: boolean; review_reasons: string[]; resolved: boolean;
  summary: { customer_request?: string; outcome?: string; actions_taken?: string[]; unresolved_items?: string[]; next_steps?: string[]; simulated?: boolean } | null;
  total_cost_usd: number; reply_ms: number | null; language: string | null;
  configuration_revision: number | null; configuration_variant: 'live' | 'draft';
}
export interface ConversationList {
  conversations: Conversation[];
  unanswered_questions: { question: string; calls: number; session_ids: string[] }[];
  counts: { needs_review: number; all: number; callbacks: number };
}
export interface Usage { month_cost_usd: number; project_cost_usd: number; project_budget_usd: number; session_budget_usd: number; speech_cost_excluded: boolean }

export const MAX_CHARACTERS = 10000;
export const MAX_DOCUMENTS = 8;
export const ANSWERS_TITLE = 'Answers to caller questions';

export const LANGUAGES = { fa: 'Farsi', en: 'English' } as const;
export const MANNERS: Record<Manner, [string, string]> = {
  brief: ['Brief', 'Answers in a sentence and moves on.'],
  friendly: ['Friendly', 'Warm and clear. Good for most businesses.'],
  detailed: ['Detailed', 'Explains more. Calls take longer.'],
};
export const TIMINGS: Record<ReplyTiming, [string, string]> = {
  patient: ['Patient', 'Waits for longer pauses.'],
  balanced: ['Balanced', 'Recommended to start.'],
  quick: ['Quick', 'Snappier, may talk over slow speakers.'],
};

export const titleCase = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
export const characters = (docs: BusinessDocument[]) => docs.reduce((n, d) => n + d.text.length, 0);

/** Human-readable differences between the live version and the draft. */
export function describeChanges(live: AgentConfig, draft: AgentConfig | null): string[] {
  if (!draft) return [];
  const changes: string[] = [];
  if (draft.business_name !== live.business_name) changes.push(`Business name: “${draft.business_name}”`);
  if (draft.opening_hours !== live.opening_hours) changes.push(draft.opening_hours ? 'Opening hours updated' : 'Opening hours removed');
  if (draft.language !== live.language) changes.push(`Language: ${LANGUAGES[draft.language]}`);
  if (draft.manner !== live.manner) changes.push(`Manner: ${MANNERS[draft.manner][0]}`);
  if (draft.reply_timing !== live.reply_timing) changes.push(`When it replies: ${TIMINGS[draft.reply_timing][0]}`);
  if (draft.voice !== live.voice) changes.push(`Voice: ${titleCase(draft.voice)}`);
  if (draft.system_prompt !== live.system_prompt) changes.push('Extra instructions updated');
  const liveDocs = new Map(live.documents.map(d => [d.title, d.text]));
  const draftDocs = new Map(draft.documents.map(d => [d.title, d.text]));
  for (const [title, text] of draftDocs) {
    if (!liveDocs.has(title)) changes.push(`Added “${title}”`);
    else if (liveDocs.get(title) !== text) changes.push(`Edited “${title}”`);
  }
  for (const title of liveDocs.keys()) if (!draftDocs.has(title)) changes.push(`Removed “${title}”`);
  return changes;
}

/** Whether one document differs from the live version (for "Not live yet" badges). */
export function documentState(live: AgentConfig, doc: BusinessDocument): 'live' | 'changed' | 'new' {
  const match = live.documents.find(d => d.title === doc.title);
  return !match ? 'new' : match.text === doc.text ? 'live' : 'changed';
}

export function roomLeft(used: number, limit = MAX_CHARACTERS): string {
  const left = Math.max(0, limit - used) / limit;
  if (left <= 0) return 'full';
  if (left < 0.08) return 'almost full';
  if (left > 0.9) return 'plenty of room';
  if (left > 0.65) return 'about three-quarters left';
  if (left > 0.42) return 'about half left';
  if (left > 0.29) return 'about a third left';
  return 'about a quarter left';
}

export interface Check { id: string; title: string; detail: string }
/** Deterministic, local checks only. They do not judge whether facts are true. */
export function knowledgeChecks(config: AgentConfig): Check[] {
  const checks: Check[] = [];
  const name = config.business_name.trim();
  if (!name || name === 'Your business') checks.push({ id: 'name', title: 'Add your business name', detail: 'Your agent uses it to introduce itself to callers.' });
  if (!config.opening_hours.trim()) checks.push({ id: 'hours', title: 'Add your opening hours', detail: 'Callers ask about them often. Without them, your agent offers a callback instead.' });
  if (!config.documents.length) checks.push({ id: 'docs', title: 'Add a document about your services', detail: 'A price list or a short description of what you offer helps the most.' });
  const seen = new Set<string>();
  for (const doc of config.documents) {
    const key = doc.title.trim().toLowerCase();
    if (seen.has(key)) checks.push({ id: `dup-${key}`, title: `Two documents are called “${doc.title}”`, detail: 'Rename or combine them so they are easy to keep up to date.' });
    seen.add(key);
    if (doc.text.trim().length < 20) checks.push({ id: `short-${key}`, title: `“${doc.title}” is very short`, detail: 'Add a few plain sentences so your agent has something useful to say.' });
  }
  if (characters(config.documents) > MAX_CHARACTERS * 0.92) checks.push({ id: 'full', title: 'Your documents are almost full', detail: 'Remove anything callers don’t ask about to make room.' });
  return checks;
}

/** Append a question and answer to the shared answers document, creating it if needed. */
export function addAnswer(config: AgentConfig, question: string, answer: string, now = new Date().toISOString()): AgentConfig {
  const entry = `Q: ${question.trim()}\nA: ${answer.trim()}`;
  const existing = config.documents.find(d => d.title === ANSWERS_TITLE);
  const documents = existing
    ? config.documents.map(d => d.title === ANSWERS_TITLE ? { ...d, text: `${d.text.trimEnd()}\n\n${entry}`, updated_at: now } : d)
    : [...config.documents, { title: ANSWERS_TITLE, text: entry, updated_at: now }];
  return { ...config, documents };
}

export function fitsKnowledge(config: AgentConfig): string | null {
  if (config.documents.length > MAX_DOCUMENTS) return `You can keep up to ${MAX_DOCUMENTS} documents. Combine or remove one first.`;
  if (characters(config.documents) > MAX_CHARACTERS) return 'That doesn’t fit. Shorten or remove a document to make room.';
  return null;
}

export const OUTCOMES: Record<Conversation['outcome'], [string, 'green' | 'warm' | 'neutral']> = {
  active: ['In progress', 'neutral'],
  callback: ['Callback booked', 'green'],
  unanswered: ['Didn’t know the answer', 'warm'],
  problem: ['Something went wrong', 'warm'],
  empty: ['Nothing was said', 'neutral'],
  answered: ['Answered', 'green'],
};

export function conversationTitle(call: Conversation): string {
  const text = (call.summary && !call.summary.simulated ? call.summary.customer_request : '') || call.first_question;
  if (!text) return call.transport === 'phone' ? 'Phone call' : 'Test conversation';
  return text.length > 72 ? `${text.slice(0, 70).trimEnd()}…` : text;
}

export function relativeDay(iso: string, now = new Date()): string {
  const date = new Date(iso);
  const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((start(now) - start(date)) / 86400000);
  if (days === 0) return `Today, ${time}`;
  if (days === 1) return `Yesterday, ${time}`;
  if (days < 7) return `${date.toLocaleDateString([], { weekday: 'short' })}, ${time}`;
  return `${date.toLocaleDateString([], { day: 'numeric', month: 'short' })}, ${time}`;
}

export function callLength(start: string, end: string | null, now = Date.now()): string {
  const seconds = Math.max(0, Math.round(((end ? Date.parse(end) : now) - Date.parse(start)) / 1000));
  if (seconds < 60) return `${seconds} s`;
  return `${Math.round(seconds / 60)} min`;
}

export function cost(value: number | null | undefined): string {
  if (value == null) return '—';
  if (value > 0 && value < 0.01) return '<$0.01';
  return `$${value.toFixed(2)}`;
}

export function seconds(ms: number | null | undefined): string {
  return ms == null ? '—' : `${(ms / 1000).toFixed(1)} s`;
}

/** A plain description of reply speed for non-technical readers. */
export function speedWord(ms: number | null | undefined): string {
  if (ms == null) return 'Not measured yet';
  if (ms < 1200) return 'Quick';
  if (ms < 2500) return 'Okay';
  return 'Slow';
}
