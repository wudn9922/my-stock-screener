import { useEffect, useState } from 'react';
import { subscribeLiveExtendedQuote, type LiveExtendedQuote } from '../market-data/liveExtendedQuotes';

/**
 * A visible US chart or watchlist row's pre/post-market price (Yahoo delayed data, polled once a minute only in the
 * extended windows while the tab is visible). `enabled` must already exclude Taiwan, indices, world
 * assets, Demo, a missing proxy and a signed-out viewer; turning it off or changing symbol stops polling.
 */
export function useLiveExtendedQuote(symbol: string, enabled: boolean): LiveExtendedQuote | undefined {
  const [state, setState] = useState<{ symbol: string; value: LiveExtendedQuote | null }>();
  useEffect(() => {
    if (!enabled) return;
    return subscribeLiveExtendedQuote(symbol, (value) => setState({ symbol, value }));
  }, [symbol, enabled]);
  return enabled && state?.symbol === symbol ? state.value ?? undefined : undefined;
}
