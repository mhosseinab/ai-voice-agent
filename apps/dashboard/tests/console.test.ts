import { describe, expect, it } from 'vitest';
import { addAnswer, ANSWERS_TITLE, callLength, conversationTitle, cost, describeChanges, documentState, fitsKnowledge, knowledgeChecks, relativeDay, roomLeft, speedWord, type AgentConfig, type Conversation } from '../src/lib/console';

const live: AgentConfig = { revision: 3, business_name: 'Acme Studio', opening_hours: 'Mon–Fri 9–17', language: 'fa', manner: 'friendly', reply_timing: 'balanced', voice: 'marin', system_prompt: 'Be kind.', documents: [{ title: 'Prices', text: 'A website starts at 2,400 euros.' }, { title: 'About us', text: 'We are a small studio in Vienna since 2012.' }] };

describe('describeChanges', () => {
  it('returns nothing without a draft or when nothing changed', () => {
    expect(describeChanges(live, null)).toEqual([]);
    expect(describeChanges(live, { ...live })).toEqual([]);
  });
  it('describes every kind of change in plain words', () => {
    const draft: AgentConfig = { ...live, business_name: 'Acme', opening_hours: '', language: 'en', manner: 'brief', reply_timing: 'patient', voice: 'cedar', system_prompt: 'Be brief.',
      documents: [{ title: 'Prices', text: 'A website starts at 2,900 euros.' }, { title: 'FAQ', text: 'Yes we do logos.' }] };
    expect(describeChanges(live, draft)).toEqual(['Business name: “Acme”', 'Opening hours removed', 'Language: English', 'Manner: Brief', 'When it replies: Patient', 'Voice: Cedar', 'Extra instructions updated', 'Edited “Prices”', 'Added “FAQ”', 'Removed “About us”']);
  });
});

describe('knowledge helpers', () => {
  it('labels documents against the live version', () => {
    expect(documentState(live, live.documents[0])).toBe('live');
    expect(documentState(live, { title: 'Prices', text: 'changed' })).toBe('changed');
    expect(documentState(live, { title: 'New', text: 'x' })).toBe('new');
  });
  it('describes remaining room without numbers', () => {
    expect(roomLeft(0)).toBe('plenty of room');
    expect(roomLeft(6700)).toBe('about a third left');
    expect(roomLeft(5000)).toBe('about half left');
    expect(roomLeft(9500)).toBe('almost full');
    expect(roomLeft(10000)).toBe('full');
  });
  it('runs only local, explainable checks', () => {
    expect(knowledgeChecks(live)).toEqual([]);
    const ids = knowledgeChecks({ ...live, business_name: 'Your business', opening_hours: '', documents: [{ title: 'A', text: 'short' }, { title: 'a', text: 'x'.repeat(9300) }] }).map(c => c.id);
    expect(ids).toEqual(['name', 'hours', 'short-a', 'dup-a', 'full']);
    expect(knowledgeChecks({ ...live, documents: [] }).map(c => c.id)).toEqual(['docs']);
  });
  it('adds answers to one shared document and reports when they do not fit', () => {
    const once = addAnswer(live, ' Open on holidays? ', ' No. ', 'T1');
    expect(once.documents.at(-1)).toEqual({ title: ANSWERS_TITLE, text: 'Q: Open on holidays?\nA: No.', updated_at: 'T1' });
    const twice = addAnswer(once, 'Logos only?', 'Yes.', 'T2');
    expect(twice.documents.filter(d => d.title === ANSWERS_TITLE)).toHaveLength(1);
    expect(twice.documents.at(-1)?.text).toBe('Q: Open on holidays?\nA: No.\n\nQ: Logos only?\nA: Yes.');
    expect(fitsKnowledge(twice)).toBeNull();
    expect(fitsKnowledge({ ...live, documents: [{ title: 'big', text: 'x'.repeat(10001) }] })).toMatch(/doesn’t fit/);
    expect(fitsKnowledge({ ...live, documents: Array.from({ length: 9 }, (_, i) => ({ title: `${i}`, text: 'x' })) })).toMatch(/up to 8/);
  });
});

describe('conversation labels', () => {
  const call = { first_question: 'How much is a six-page website and when could you start?', summary: null, transport: 'browser' } as unknown as Conversation;
  it('uses a real summary, then the first question, then a neutral title', () => {
    expect(conversationTitle({ ...call, first_question: 'Open on Sunday?' })).toBe('Open on Sunday?');
    expect(conversationTitle({ ...call, summary: { customer_request: 'Price for six pages' } })).toBe('Price for six pages');
    expect(conversationTitle({ ...call, summary: { customer_request: 'sample', simulated: true }, first_question: 'Hi' })).toBe('Hi');
    expect(conversationTitle({ ...call, first_question: '', transport: 'phone' })).toBe('Phone call');
    expect(conversationTitle({ ...call, first_question: 'x'.repeat(100) })).toHaveLength(71);
  });
  it('formats time, length, cost and speed plainly', () => {
    const now = new Date(2026, 11, 6, 15, 0);
    expect(relativeDay(new Date(2026, 11, 6, 10, 42).toISOString(), now)).toMatch(/^Today, /);
    expect(relativeDay(new Date(2026, 11, 5, 10, 42).toISOString(), now)).toMatch(/^Yesterday, /);
    expect(callLength('2026-01-01T00:00:00Z', '2026-01-01T00:00:20Z')).toBe('20 s');
    expect(callLength('2026-01-01T00:00:00Z', '2026-01-01T00:02:10Z')).toBe('2 min');
    expect(cost(0.004)).toBe('<$0.01');
    expect(cost(0.06)).toBe('$0.06');
    expect(cost(undefined)).toBe('—');
    expect(speedWord(900)).toBe('Quick');
    expect(speedWord(3000)).toBe('Slow');
    expect(speedWord(null)).toBe('Not measured yet');
  });
});
