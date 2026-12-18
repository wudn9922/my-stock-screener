import { useEffect, useState, useSyncExternalStore } from 'react';
import type { LiveExtendedQuote } from '../market-data/liveExtendedQuotes';
import { currentExtendedQuoteScope, subscribeLiveExtendedQuote } from '../market-data/extendedQuotePolls';
import { accessState } from '../auth/access';
const serverScope = () => undefined;

/**
 * A visible US chart or watchlist row's delayed Yahoo pre/post-market price. Charts have a 60-second clock;
 * watchlist rows share the bounded rotation in the visible extended session. `enabled` must already exclude Taiwan, indices, world
 * assets, Demo, a missing proxy and a signed-out viewer; turning it off or changing symbol stops polling.
 */
export function useLiveExtendedQuote(symbol: string, enabled: boolean, mode: 'chart' | 'board' = 'chart'): LiveExtendedQuote | undefined {
  const scope = useSyncExternalStore(accessState.subscribe, currentExtendedQuoteScope, serverScope);
  const [state, setState] = useState<{ symbol: string; value: LiveExtendedQuote | null; scope: string }>();
  useEffect(() => {
    if (!enabled || !scope) return;
    return subscribeLiveExtendedQuote(symbol, (value) => setState({ symbol, value, scope }), mode);
  }, [symbol, scope, enabled, mode]);
  return enabled && state?.symbol === symbol && state.scope === scope ? state.value ?? undefined : undefined;
}
