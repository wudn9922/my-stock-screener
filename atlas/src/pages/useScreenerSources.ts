import { useCallback, useEffect, useRef, useState } from 'react';
import { type GroupItem } from '../report/schema';
import { getScreenerPeFigures, type ScreenerPeFigures } from '../app/dataSources';
import { fetchTrendingStocks, type TrendingStocksResult } from '../report/trendingStocks';
import { loadUniverse, type UniverseLoadResult, type UniverseMarketKey } from '../report/universe';
import type { GrowthFile } from '../fundamentals/growthData';
import { loadPeRiverFile, type PeRiverFile } from '../fundamentals/peRiverRank';

export type UniverseState = { status: 'idle' } | { status: 'loading' } | UniverseLoadResult;

export function useUniverse(market: UniverseMarketKey | null) {
  const [state, setState] = useState<UniverseState>({ status: 'idle' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!market) return;
    let live = true;
    setState((previous) => (previous.status === 'ok' ? previous : { status: 'loading' }));
    void loadUniverse().then((result) => {
      if (live) setState(result);
    });
    return () => {
      live = false;
    };
  }, [market, attempt]);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { state, retry };
}

export function useTrendingStocks(wanted: boolean) {
  const [state, setState] = useState<TrendingStocksResult>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!wanted) return;
    const abort = new AbortController();
    setState(undefined);
    void fetchTrendingStocks(abort.signal).then(result => {
      if (!abort.signal.aborted) setState(result);
    });
    return () => abort.abort();
  }, [wanted, attempt]);
  return { state, retry: () => setAttempt(n => n + 1) };
}

/** One shared market snapshot for growth conditions, EPS sorting and the visible fundamental cells. */
export function useGrowth(wanted: boolean, market: 'TW' | 'US', attempt = 0) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; attempt: number; file: GrowthFile | null; sourceFailed: boolean } | null>(null);
  const lastAttempt = useRef(0);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    // An explicit retry bypasses the provider's failed-request cooldown.
    const refresh = attempt !== lastAttempt.current;
    lastAttempt.current = attempt;
    void import('../fundamentals/GrowthProvider')
      .then(async ({ loadMarketGrowth, growthSourceStatus }) => {
        const file = await loadMarketGrowth(market, refresh);
        const { reportFailed, yahooFailed } = growthSourceStatus();
        if (live) setLoaded({ market, attempt, file, sourceFailed: reportFailed || (market === 'US' && yahooFailed) });
      })
      .catch(() => { if (live) setLoaded({ market, attempt, file: null, sourceFailed: true }); });
    return () => { live = false; };
  }, [wanted, market, attempt]);
  // Neither another market nor the result of a previous retry may verify this request.
  const current = loaded?.market === market && loaded.attempt === attempt ? loaded : null;
  return { growth: current?.file, loading: wanted && current === null, sourceFailed: current?.sourceFailed ?? false };
}

/** Load the entire source group, never just the virtualized rows or another market's figures. */
export function useScreenerPe(wanted: boolean, market: 'TW' | 'US', items: readonly GroupItem[], attempt: number) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; items: readonly GroupItem[]; attempt: number; data: ScreenerPeFigures | null }>();
  useEffect(() => {
    if (!wanted) {
      // Keep usable figures for row display; a failed request must not masquerade as a fresh load.
      setLoaded(previous => previous?.data === null ? undefined : previous);
      return;
    }
    let live = true;
    void getScreenerPeFigures(items, market, undefined, attempt > 0).then(data => {
      if (live) setLoaded({ market, items, attempt, data });
    }).catch(() => { if (live) setLoaded({ market, items, attempt, data: null }); });
    return () => { live = false; };
  }, [wanted, market, items, attempt]);
  return loaded?.market === market && loaded.items === items && loaded.attempt === attempt ? loaded.data : undefined;
}

/** The market's P/E river percentiles (one small file); undefined while loading, null when unavailable. */
export function useScreenerPeRiver(wanted: boolean, market: 'TW' | 'US', attempt: number) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; attempt: number; data: PeRiverFile | null }>();
  useEffect(() => {
    if (!wanted) {
      // Keep usable figures for row display; a failed request must not masquerade as a fresh load.
      setLoaded(previous => previous?.data === null ? undefined : previous);
      return;
    }
    let live = true;
    void loadPeRiverFile(market).then(data => {
      if (live) setLoaded({ market, attempt, data });
    }).catch(() => { if (live) setLoaded({ market, attempt, data: null }); });
    return () => { live = false; };
  }, [wanted, market, attempt]);
  return loaded?.market === market && loaded.attempt === attempt ? loaded.data : undefined;
}
