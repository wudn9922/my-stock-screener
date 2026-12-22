import { useEffect, useRef, useState } from 'react';
import { getStorageContextKey } from '../auth/storage';
import type { BarResult, MarketDataProvider, Timeframe } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { inRegularSession, LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import { readWorkspaceBars } from '../market-data/twRealtime';
import { marketCalendar } from '../market-data/MarketCalendar';
import { watchIntradayRefresh } from '../market-data/intradayRefresh';
import { yahooOrigin } from '../market-data/YahooSource';

const isYahoo = (result: BarResult | null): result is BarResult => !!result && !result.archive
  && result.dataState !== 'simulated' && (result.realtime
    ? result.realtime.kind === 'yahoo' : !!yahooOrigin(result.source));

/**
 * Regular-session 5-minute bars for the open chart's volume readouts. A 5m chart reuses its own bars;
 * other timeframes read the provider's cached 5m series once the chart has loaded, then at most once a
 * minute while the symbol's market is in session and the page is visible. Symbols without 5m data
 * (static official series, world assets) make no request.
 */
export function useIntradayVolumeBars(
  symbol: string,
  timeframe: Timeframe,
  provider: MarketDataProvider,
  chartResult: BarResult | null,
  enabled: boolean,
  visibleIntradayChart = false,
  mode: 'legacy' | 'forecast' | 'tw-yahoo-fallback' = 'legacy',
): BarResult | null {
  const [loaded, setLoaded] = useState<{ key: string; result: BarResult | null }>();
  const stockForecast = mode === 'forecast', twFallback = mode === 'tw-yahoo-fallback';
  const context = mode === 'legacy' ? '' : getStorageContextKey();
  const privateRead = !twFallback && visibleIntradayChart && !!chartResult?.realtime;
  const key = `${provider.id}:${symbol}:${privateRead ? 'twRealtime=fugle-v1' : 'public'}:${mode}:${context}`;
  const seenChart = useRef<{ result: BarResult | null; context: string } | undefined>(undefined);
  if (!seenChart.current || seenChart.current.result !== chartResult) seenChart.current = { result: chartResult, context };
  const yahooSeed = twFallback && timeframe === '5m' && seenChart.current.context === context && isYahoo(chartResult) ? chartResult : null;
  const yahooSeedAt = (yahooSeed?.asOf ?? 0) * 1000;
  const fallbackClock = useRef<{ key: string; lastAttempt: number } | undefined>(undefined);
  // Wait for the chart's own load: its timeframe is settled and it never competes with this request.
  // On the volume tab a kept 5m chart no longer refreshes. Reuse the chart only while it is
  // actually visible; own a single bounded regular-session reader on the separate volume tab.
  const reuseChart = timeframe === '5m' && (twFallback ? visibleIntradayChart && !!yahooSeed : !stockForecast || visibleIntradayChart);
  const fetchOwn = enabled && !reuseChart && chartResult !== null;
  useEffect(() => {
    if (!fetchOwn) return;
    const abort = new AbortController();
    let pending = false;
    let readOnce = false;
    let firstReadSession: number | undefined;
    let unverifiedReadDay: string | undefined;
    let catchupSession: number | undefined;
    let stillMissingFinal = true;
    const load = async () => {
      if (pending || abort.signal.aborted) return;
      pending = true;
      try {
        const timeframes = await provider.getSymbolTimeframes?.(symbol, abort.signal);
        if (timeframes && !timeframes.includes('5m')) {
          setLoaded({ key, result: null });
          abort.abort();
          return;
        }
        const result = await readWorkspaceBars(provider, symbol, '5m', abort.signal, privateRead, stockForecast && readOnce);
        readOnce = true;
        if (!abort.signal.aborted) {
          if (twFallback && (getStorageContextKey() !== context || !isYahoo(result))) return;
          setLoaded({ key, result });
          const close = marketCalendar.session(getMarketProfile(symbol), Date.now())?.close;
          stillMissingFinal = !!close && (result.nativeVolumeReceipt?.completedThrough ?? 0) < close;
        }
      } catch {
        if (!abort.signal.aborted) setLoaded((value) => !stockForecast && value?.key === key ? value : { key, result: null });
      } finally {
        pending = false;
      }
    };
    if (twFallback) {
      const profile = getMarketProfile(symbol);
      if (fallbackClock.current?.key !== key) fallbackClock.current = { key, lastAttempt: -Infinity };
      const clock = fallbackClock.current;
      // Moving from a 5m chart to its kept volume tab uses its existing Yahoo snapshot first.
      // The one workspace reader then takes over at the normal cadence, without another fetch on mount.
      if (yahooSeedAt > 0) clock.lastAttempt = Math.max(clock.lastAttempt, yahooSeedAt);
      const stop = watchIntradayRefresh(clock, LIVE_INTERVAL_MS, async () => {
        const now = Date.now();
        await marketCalendar.ensure(now);
        if (!abort.signal.aborted && !document.hidden && inRegularSession(profile, now, 0)) await load();
      });
      return () => { abort.abort(); stop(); };
    }
    if (stockForecast) {
      const profile = getMarketProfile(symbol);
      const stop = watchIntradayRefresh({ lastAttempt: -Infinity }, LIVE_INTERVAL_MS, async () => {
        await marketCalendar.ensure(Date.now());
        if (abort.signal.aborted || document.hidden) return;
        const now = Date.now() / 1000;
        const session = marketCalendar.session(profile, now * 1000);
        if (session === null) return; // known exchange holiday
        if (session === undefined) {
          // A published calendar outage is not evidence of a holiday. One observed native session
          // can still identify Black Friday; without that evidence no forecast or polling is allowed.
          const day = sessionDate(now, profile);
          if (unverifiedReadDay !== day) { unverifiedReadDay = day; await load(); }
          return;
        }
        if (firstReadSession !== session.open) {
          firstReadSession = session.open;
          await load(); // one visible snapshot, including pre-open or returning after close
          return;
        }
        if (now >= session.open && now < session.close) { await load(); return; }
        if (session.earlyClose || !stillMissingFinal || now < session.close) return;
        if (now < session.close + 15 * 60) { await load(); return; }
        // Delayed US data: one last catch-up after expected delivery, not continuous postmarket polling.
        if (catchupSession !== session.open && now >= session.close + 21 * 60 && now < session.close + 23 * 60) {
          catchupSession = session.open;
          await load();
        }
      });
      return () => { abort.abort(); stop(); };
    }
    void load();
    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      void marketCalendar.ensure(Date.now()).then(() => {
        if (!abort.signal.aborted && !document.hidden && inRegularSession(getMarketProfile(symbol), Date.now())) void load();
      });
    }, LIVE_INTERVAL_MS);
    return () => {
      abort.abort();
      clearInterval(timer);
    };
  }, [fetchOwn, key, provider, symbol, privateRead, stockForecast, twFallback, yahooSeedAt, context]);
  if (!enabled) return null;
  if (reuseChart) return chartResult;
  const result = loaded?.key === key ? loaded.result : null;
  return yahooSeed && (yahooSeed.asOf ?? 0) > (result?.asOf ?? -1) ? yahooSeed : result;
}
