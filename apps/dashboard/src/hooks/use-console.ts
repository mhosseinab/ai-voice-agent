import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './use-session';
import { describeChanges, type AgentConfig, type ConfigView, type ConversationList, type Usage } from '../lib/console';

export type SaveState = 'idle' | 'saving' | 'saved' | 'error';

/** Shared operator state: the live version, the working draft, calls and usage. */
export function useConsole(demo: boolean, healthKnown: boolean) {
  const [view, setView] = useState<ConfigView | null>(null);
  const [working, setWorking] = useState<AgentConfig | null>(null);
  const [saveState, setSaveState] = useState<SaveState>('idle');
  const [error, setError] = useState('');
  const [needsSignIn, setNeedsSignIn] = useState(false);
  const [calls, setCalls] = useState<ConversationList | null>(null);
  const [callsBusy, setCallsBusy] = useState(false);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<AgentConfig | null>(null);
  const workingRef = useRef<AgentConfig | null>(null);
  const show = useCallback((config: AgentConfig | null) => { workingRef.current = config; setWorking(config); }, []);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saving = useRef<Promise<void> | null>(null);

  const authorize = useCallback(async () => { if (demo) await api('/auth/demo', {}).catch(() => undefined); }, [demo]);
  const handle = useCallback((e: unknown, fallback: string) => {
    const message = e instanceof Error ? e.message : fallback;
    if (/sign in/i.test(message)) setNeedsSignIn(true);
    setError(message);
  }, []);
  const accept = useCallback((next: ConfigView) => {
    setView(next);
    if (!pending.current) show(next.draft ?? next.configuration);
    setNeedsSignIn(false);
  }, [show]);

  const load = useCallback(async () => {
    try { await authorize(); accept(await api<ConfigView>('/configuration')); setError(''); }
    catch (e) { handle(e, 'Unable to load your settings.'); }
  }, [accept, authorize, handle]);
  const loadCalls = useCallback(async () => {
    setCallsBusy(true);
    try { await authorize(); setCalls(await api<ConversationList>('/conversations')); }
    catch (e) { handle(e, 'Unable to load conversations.'); }
    finally { setCallsBusy(false); }
  }, [authorize, handle]);
  const loadUsage = useCallback(async () => {
    try { await authorize(); setUsage(await api<Usage>('/usage')); } catch { /* optional figure */ }
  }, [authorize]);
  const refresh = useCallback(async () => { await Promise.all([load(), loadCalls(), loadUsage()]); }, [load, loadCalls, loadUsage]);

  useEffect(() => { if (healthKnown) void refresh(); }, [healthKnown, refresh]);

  const flush = useCallback(async () => {
    if (timer.current) { clearTimeout(timer.current); timer.current = null; }
    if (saving.current) await saving.current;
    const next = pending.current;
    if (!next) return;
    pending.current = null;
    setSaveState('saving');
    saving.current = (async () => {
      try {
        const result = await api<ConfigView>('/configuration/draft', next);
        setView(result);
        if (!pending.current) show(result.draft ?? result.configuration);
        setSaveState('saved'); setError('');
      } catch (e) { setSaveState('error'); handle(e, 'Your change could not be saved.'); }
      finally { saving.current = null; }
    })();
    await saving.current;
  }, [handle, show]);

  /** Apply an edit immediately on screen and save it as a draft shortly after. */
  const edit = useCallback((change: (config: AgentConfig) => AgentConfig, immediate = false) => {
    // Computed synchronously so an immediate flush always sees the newest edit.
    const current = pending.current ?? workingRef.current;
    if (!current) return;
    const next = change(current);
    pending.current = next;
    show(next);
    setSaveState('saving');
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), immediate ? 0 : 700);
  }, [flush, show]);

  const action = useCallback(async (path: string, body?: unknown) => {
    setBusy(true); setError('');
    try { await flush(); const result = await api<ConfigView>(path, body ?? {}); pending.current = null; setView(result); show(result.draft ?? result.configuration); return true; }
    catch (e) { handle(e, 'That did not work. Please try again.'); return false; }
    finally { setBusy(false); }
  }, [flush, handle, show]);

  const publish = useCallback(() => action('/configuration/publish', { revision: view?.configuration.revision ?? 0 }), [action, view]);
  const discard = useCallback(() => action('/configuration/draft/discard'), [action]);
  const restorePrevious = useCallback(() => action('/configuration/restore', { revision: view?.configuration.revision ?? 0 }), [action, view]);

  const review = useCallback(async (ids: string[], resolved: boolean) => {
    try { for (const id of ids) await api(`/conversations/${id}/review`, { resolved }); await loadCalls(); }
    catch (e) { handle(e, 'Unable to update this conversation.'); }
  }, [handle, loadCalls]);

  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const live = view?.configuration ?? null;
  const changes = live ? describeChanges(live, working && JSON.stringify(working) !== JSON.stringify(live) ? working : view?.draft ?? null) : [];
  return { view, live, working, changes, hasDraft: changes.length > 0, saveState, error, dismissError: () => setError(''), needsSignIn,
    calls, callsBusy, usage, busy, refresh, load, loadCalls, loadUsage, edit, flush, publish, discard, restorePrevious, review };
}

export type ConsoleState = ReturnType<typeof useConsole>;
