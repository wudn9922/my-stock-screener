import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { settingsApi, type ParameterStock } from './settingsApi';
import { useWhileActive } from '../app/pageActivity';

let revision = 0;
const listeners = new Set<() => void>();
export function stockParametersChanged() {
  revision++;
  listeners.forEach(listener => listener());
}
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

/** No cross-account cache or fallback to someone else's report settings. */
export function useStockParameters(enabled = true) {
  useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  // A hidden kept page reloads only once it is on screen again, and only if parameters or the account changed.
  const version = useWhileActive(useSyncExternalStore(subscribe, () => revision));
  const context = getStorageContextKey();
  const loadContext = useWhileActive(context);
  const [state, setState] = useState<{ context: string; stocks: ParameterStock[]; error: string | null }>();
  const pending = useRef(0);
  const reload = useCallback(async (signal?: AbortSignal) => {
    const request = ++pending.current;
    const current = () => !signal?.aborted && request === pending.current && loadContext === getStorageContextKey();
    try {
      const stocks = await settingsApi<ParameterStock[]>('stocks.list', {}, signal);
      if (current()) setState({ context: loadContext, stocks, error: null });
    } catch (error) {
      if (current()) setState(previous => ({ context: loadContext,
        stocks: previous?.context === loadContext ? previous.stocks : [], error: '無法載入已保存的均線參數，請重新載入後再試。' }));
      throw error;
    }
  }, [loadContext]);
  useEffect(() => {
    if (!enabled) return;
    const abort = new AbortController();
    void reload(abort.signal).catch(() => undefined);
    return () => abort.abort();
  }, [enabled, reload, version]);
  return { ...(enabled && state?.context === context
    ? { ...state, ready: !state.error }
    : { context, stocks: [], error: null, ready: false }), reload };
}
