import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import { getMarketProfile } from '../market-data/MarketProfile';
import { defaultMarketProxyUrl } from '../market-data/EdgeYahooProvider';
import { inRegularSession, isLiveSymbol, liveQuotes } from '../market-data/LiveQuotes';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import {
  acceptHeaderQuote, loadHeaderQuote, selectChartHeaderQuote, subscribeTaiwanHeaderQuote,
  type HeaderQuote, type HeaderQuoteOwner, type OwnedHeaderQuote,
} from './chartHeaderQuote';

interface Options {
  symbol: string;
  providerId: string;
  provider: MarketDataProvider;
  ready: boolean;
  active: boolean;
  reloadToken: number;
  history?: HeaderQuote;
}

/** Sources already owned by the workspace; this hook never loads a chart or polls its bars. */
export function useChartHeaderQuote({ symbol, providerId, provider, ready, active, reloadToken, history }: Options) {
  const owner: HeaderQuoteOwner = useMemo(() => ({ symbol, provider: providerId }), [symbol, providerId]);
  const current = useRef<HeaderQuoteOwner | null>(owner);
  useLayoutEffect(() => {
    current.current = owner;
    return () => { current.current = null; };
  }, [owner]);
  const [observation, setObservation] = useState<OwnedHeaderQuote | null>(null);
  const order = useRef(0);
  const publish = useCallback((value: HeaderQuote, sequence: number) => {
    if (current.current !== owner) return;
    setObservation(previous => acceptHeaderQuote(current.current, previous, owner, value, sequence));
  }, [owner]);
  // Chart refresh callers keep their existing abort checks and chart ownership.
  const receiveHeaderQuote = useCallback((quote: Quote, receivedAt?: number) => {
    publish({ quote, receivedAt }, ++order.current);
  }, [publish]);
  useEffect(() => {
    if (ready) {
      const sequence = ++order.current;
      return loadHeaderQuote(provider, symbol, quote => publish({ quote }, sequence));
    }
  }, [provider, ready, reloadToken, publish, symbol]);

  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
  const market = getMarketProfile(symbol);
  const enabled = active && ready && providerId === 'market' && market.market === 'TW'
    && !!defaultMarketProxyUrl() && isLiveSymbol(symbol);
  const fastOwner = useMemo(() => enabled && access.status === 'ready' ? { owner } : null, [access.status, enabled, owner]);
  const [firstTaiwan, setFirstTaiwan] = useState<{ key: NonNullable<typeof fastOwner>; entry: HeaderQuote | null } | null>(null);
  useEffect(() => {
    if (fastOwner) return subscribeTaiwanHeaderQuote(liveQuotes(), symbol, entry => setFirstTaiwan({ key: fastOwner, entry }));
  }, [fastOwner, symbol]);

  return {
    ...selectChartHeaderQuote(owner, observation, history, {
      enabled, status: access.status,
      inSession: enabled && inRegularSession(market, Date.now(), 0),
      entry: fastOwner && firstTaiwan?.key === fastOwner ? firstTaiwan.entry : undefined,
    }),
    receiveHeaderQuote,
  };
}
