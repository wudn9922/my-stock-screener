import { useEffect, useLayoutEffect, useMemo, useState } from 'react';
import type { Drawing } from '../drawing/DrawingModel';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import { marketCalendar } from '../market-data/MarketCalendar';
import type { BarResult, Quote } from '../market-data/MarketDataProvider';
import { getMarketProfile } from '../market-data/MarketProfile';
import { fetchMaRecommendation, recommendedPeriods } from '../report/maRecommendation';
import type { EntrySource } from './EntryForm';
import type { TickRule } from './entrySizing';
import { completedDailyBars, entryMaChoices, entryQuoteState, entryReference, latestCompletedSession, observedStopTouch, type CompletedEntrySession } from './entrySources';

export interface StockEntryInput {
  symbol: string;
  /** The open daily chart, when there is one; otherwise `loadDaily` is asked. Keep `loadDaily` stable. */
  daily: BarResult | null;
  loadDaily: (signal: AbortSignal) => Promise<BarResult>;
  indicators: IndicatorInstance[]; defaultDailyMA: boolean; drawings: Drawing[]; quote: Quote | null; tickRule: TickRule;
}
const stockUnit: EntrySource['unit'] = { kind: 'stock' };

/** What the calculator needs for a listed stock: a dated reference price, finished daily bars and the chart's own lines. */
export function useStockEntry({ symbol, daily, loadDaily, indicators, defaultDailyMA, drawings, quote, tickRule }: StockEntryInput): EntrySource {
  const market = getMarketProfile(symbol);
  const [nowMs, setNowMs] = useState(Date.now);
  useEffect(() => {
    const tick = () => setNowMs(Date.now());
    tick();
    const id = window.setInterval(tick, LIVE_INTERVAL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => { window.clearInterval(id); document.removeEventListener('visibilitychange', tick); };
  }, []);
  const [completed, setCompleted] = useState<CompletedEntrySession | null>(null);
  useEffect(() => {
    let active = true;
    void marketCalendar.ensure(nowMs).then(() => {
      if (!active) return;
      const latest = latestCompletedSession(symbol, nowMs);
      setCompleted(previous => previous?.day === latest?.day && previous?.closesAt === latest?.closesAt ? previous : latest);
    });
    return () => { active = false; };
  }, [nowMs, symbol]);
  // A quote can arrive between clock ticks; without this it would look like a future print.
  useLayoutEffect(() => setNowMs(Date.now()), [quote]);

  // Daily bars: the open daily chart when there is one, otherwise loaded here.
  const [loaded, setLoaded] = useState<BarResult | 'failed' | null>(null);
  const completedDay = completed?.day;
  useEffect(() => {
    if (daily) return;
    const abort = new AbortController();
    loadDaily(abort.signal)
      .then(result => { if (!abort.signal.aborted) setLoaded(result); })
      .catch(() => { if (!abort.signal.aborted) setLoaded(previous => previous ?? 'failed'); });
    return () => abort.abort();
  }, [loadDaily, daily, completedDay]);
  const barResult = daily ?? (loaded === 'failed' ? null : loaded);
  const available = useMemo(() => completedDailyBars(symbol, barResult, completed, nowMs), [symbol, barResult, completed, nowMs]);
  const history = available?.tooOld ? null : available;

  const reference = entryReference(symbol, quote, nowMs, completed, barResult, history);
  const note = !reference ? '' : reference.day ? `${shortDay(reference.day)} ${reference.label}` : `${reference.label}（${taipeiTime(reference.asOf! * 1000)} 台北）`;

  const [periods, setPeriods] = useState<number[]>([]);
  useEffect(() => {
    const abort = new AbortController();
    void fetchMaRecommendation(symbol, undefined, undefined, abort.signal).then(response => {
      if (!abort.signal.aborted && response.status === 'ok') setPeriods(recommendedPeriods(response.data));
    });
    return () => abort.abort();
  }, [symbol]);
  const maChoices = useMemo(() => entryMaChoices(symbol, indicators, defaultDailyMA, periods), [symbol, indicators, defaultDailyMA, periods]);

  return {
    symbol, market: market.market, currency: market.currency, tickRule, unit: stockUnit,
    reference: reference && { price: reference.price, note }, history, maChoices, drawings,
    barsLoading: !barResult && loaded !== 'failed',
    noBars: available ? `日 K 只到 ${available.day.replaceAll('-', '/')}，資料太舊` : '沒有可用的日 K',
    touched: stop => observedStopTouch(entryQuoteState(symbol, quote, nowMs, completed, barResult), quote, stop),
  };
}
export const shortDay = (value: string) => value.slice(5).replace('-', '/');
export const taipeiTime = (ms: number) => new Intl.DateTimeFormat('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Taipei' }).format(ms);
