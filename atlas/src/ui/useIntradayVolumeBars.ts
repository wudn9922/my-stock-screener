import { useEffect, useState } from 'react';
import { getStorageContextKey } from '../auth/storage';
import type { BarResult, MarketDataProvider, Timeframe } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { inRegularSession, LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import { readWorkspaceBars } from '../market-data/twRealtime';
import { marketCalendar } from '../market-data/MarketCalendar';
import { watchIntradayRefresh } from '../market-data/intradayRefresh';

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
  stockForecast = false,
): BarResult | null {
  const [loaded, setLoaded] = useState<{ key: string; result: BarResult | null }>();
  const privateRead = visibleIntradayChart && !!chartResult?.realtime;
  const key = `${provider.id}:${symbol}:${privateRead ? 'twRealtime=fugle-v1' : 'public'}:${stockForecast ? getStorageContextKey() : ''}`;
  // Wait for the chart's own load: its timeframe is settled and it never competes with this request.
  // On the volume tab a kept 5m chart no longer refreshes. Reuse the chart only while it is
  // actually visible; own a single bounded regular-session reader on the separate volume tab.
  const reuseChart = timeframe === '5m' && (!stockForecast || visibleIntradayChart);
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
  }, [fetchOwn, key, provider, symbol, privateRead, stockForecast]);
  if (!enabled) return null;
  if (reuseChart) return chartResult;
  return loaded?.key === key ? loaded.result : null;
}
