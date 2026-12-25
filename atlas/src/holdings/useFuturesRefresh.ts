import { useEffect } from 'react';
import { usePageActive } from '../app/pageActivity';
import type { MexcStore } from './mexc';
/** The total includes every connected account, so refresh even accounts outside the selected list. */
export function useFuturesRefresh(
  store: MexcStore,
  accountIds: string,
  disabled: boolean,
  updated: string,
  selectedId = '',
) {
  const active = usePageActive();
  useEffect(() => {
    if (disabled || !active || !accountIds) return;
    const refresh = () => {
      if (document.visibilityState === 'visible')
        for (const id of accountIds.split(',')) {
          void store.loadHistory(id);
          // The selected panel guards unsaved cost/key edits. A spot sync includes open contracts.
          if (id !== selectedId) void store.refreshSpot(id);
          void store.loadFutures(id);
        }
    };
    refresh();
    const timer = setInterval(refresh, 60000);
    // A page reopened inside the exchange cooldown syncs when it ends, not up to a minute later.
    const wait = Date.parse(store.getSnapshot().state.retryAt ?? '') - Date.now();
    const resume = wait > 0 && wait <= 60000 ? setTimeout(refresh, wait + 500) : undefined;
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      clearInterval(timer);
      clearTimeout(resume);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [store, accountIds, disabled, active, updated, selectedId]);
}
