import { defaultMovingAverage } from '../app/defaultMovingAverage';
import { drawingVisible, type Drawing } from '../drawing/DrawingModel';
import { sma } from '../indicators/MovingAverage';
import { ema } from '../indicators/ExponentialMovingAverage';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { LIVE_MAX_INTERVAL_MS, inRegularSession } from '../market-data/LiveQuotes';
import type { Quote, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import type { Strategy } from './entrySizing';

export function entryMaChoices(symbol: string, indicators: readonly IndicatorInstance[], defaultVisible: boolean, recommended: readonly number[]) {
  const chart = indicators.filter(i => i.symbol === symbol && i.scope.timeframe === '1D' && ['SMA', 'EMA'].includes(i.type) && i.visible);
  const fallback = defaultMovingAverage(symbol, '1D');
  const fromChart = [
    ...chart.map(indicator => ({ indicator, source: '圖表均線' })),
    ...(defaultVisible ? [{ indicator: fallback, source: '圖表預設' }] : []),
  ];
  return [
    ...fromChart,
    ...Array.from(new Set(recommended)).filter(period => Number.isSafeInteger(period) && period >= 1 &&
      !chart.some(i => i.type === 'SMA' && i.source === 'close' && i.period === period))
      .map(period => ({ indicator: { ...fallback, id: 'risk-recommended-sma:' + period, type: 'SMA' as const, period }, source: '建議均線' })),
  ];
}

export function previousMA(symbol: string, result: BarResult | null, completed: CompletedEntrySession | null, indicator: IndicatorInstance | undefined, nowMs: number) {
  const expectedDay = completed?.day;
  if (!completed || !expectedDay || !indicator || indicator.symbol !== symbol || indicator.scope.timeframe !== '1D' || (!['SMA', 'EMA'].includes(indicator.type) || !Number.isSafeInteger(indicator.period) || indicator.period < 1)
    || !result || result.dataState === 'simulated' || result.cacheStatus === 'stale' || result.sourceStale || result.archive?.incomplete || result.priceBasis !== 'split-adjusted') return null;
  const profile = getMarketProfile(symbol);
  const bars = result.bars.filter(bar => calendarDate(bar.time, profile) <= expectedDay);
  const last = bars.at(-1);
  if (!last || last.noTrade || calendarDate(last.time, profile) !== expectedDay) return null;
  const inArchive = result.archive && result.archive.status !== 'split' && result.archive.lastDate >= expectedDay;
  if (!inArchive) {
    const close = entryCloseReference(symbol, result.quote ?? null, nowMs, completed);
    if (!close || Math.abs(close.price - last.close) >= .005) return null;
  }
  const value = (indicator.type === 'EMA' ? ema : sma)(bars, indicator.period, indicator.source).at(-1)?.value;
  return value && Number.isFinite(value) && value > 0 ? value : null;
}
export function drawingLevels(drawings: readonly Drawing[], symbol: string, strategy: Strategy) {
  const isBox = strategy === 'boxBottom' || strategy === 'boxBreak';
  return drawings.flatMap(d => {
    if (!drawingVisible(d, symbol, '1D')) return [];
    if (isBox ? d.type !== 'rectangle' : d.type !== 'horizontal' && d.type !== 'ray') return [];
    const prices = d.points.map(p => p.price);
    if (prices.length < (isBox ? 2 : 1) || prices.some(p => !Number.isFinite(p) || p <= 0)) return [];
    const price = strategy === 'boxBottom' ? Math.min(...prices) : strategy === 'boxBreak' ? Math.max(...prices) : prices[0]!;
    return [{ id: d.id, price, label: isBox ? (strategy === 'boxBottom' ? '箱底' : '箱頂') : '圖上水平價位' }];
  });
}

export interface CompletedEntrySession { day: string; closesAt: number }

/** Only a same-session close observation can drive the confirmed-close message. */
export function entryCloseReference(symbol: string, quote: Quote | null, nowMs: number, session: CompletedEntrySession | null, daily?: BarResult | null) {
  if (!session || session.closesAt * 1000 > nowMs) return null;
  const profile = getMarketProfile(symbol);
  const closingAuction = (asOf: number) => asOf >= session.closesAt && asOf <= session.closesAt + 15 * 60
    && asOf * 1000 <= nowMs && sessionDate(asOf, profile) === session.day;
  if (quote?.symbol === symbol && quote.cacheStatus !== 'stale' && quote.dataState !== 'simulated') {
    const confirmed = quote.regularSessionPrint;
    if (confirmed && Number.isFinite(confirmed.price) && confirmed.price > 0 && closingAuction(confirmed.asOf)) return confirmed;
    // A direct live regular-market trade can be usable without a separate
    // corroborated field. Never substitute a retrieval or daily bucket timestamp.
    if (quote.dataState === 'live' && Number.isFinite(quote.price) && quote.price > 0 && closingAuction(quote.asOf)) return quote;
  }
  if (!daily?.archive || daily.archive.incomplete || daily.archive.status === 'split' || daily.archive.lastDate < session.day
    || daily.cacheStatus === 'stale' || daily.sourceStale || daily.dataState === 'simulated') return null;
  const bar = daily.bars.filter(b => calendarDate(b.time, profile) <= session.day).at(-1);
  return bar && !bar.noTrade && calendarDate(bar.time, profile) === session.day && Number.isFinite(bar.close) && bar.close > 0
    ? { price:bar.close, asOf:session.closesAt } : null;
}

/** A fetch timestamp does not make an old trade fresh. No feed here proves a security halt. */
export function entryQuoteState(symbol: string, quote: Quote | null, nowMs: number, completed: CompletedEntrySession | null = null, daily?: BarResult | null) {
  const profile = getMarketProfile(symbol);
  const open = inRegularSession(profile, nowMs, 0);
  if (!open && entryCloseReference(symbol, quote, nowMs, completed, daily)) return 'closed';
  if (!quote || quote.symbol !== symbol || !Number.isFinite(quote.price) || quote.price <= 0 ||
      !Number.isFinite(quote.asOf) || quote.asOf <= 0 || quote.asOf * 1000 > nowMs) return 'unknown';
  if (quote.cacheStatus === 'stale') return 'stale';
  if (quote.dataState === 'simulated') return 'unknown';
  if (open && nowMs - quote.asOf * 1000 > LIVE_MAX_INTERVAL_MS) return 'stale';
  if (!open) return completed && sessionDate(quote.asOf, profile) < completed.day ? 'stale' : 'unknown';
  return quote.dataState === 'live' ? 'live' : quote.dataState === 'delayed' ? 'delayed' : 'unknown';
}

/** A delayed observation can document a past touch, never the current execution state. */
export function observedStopTouch(state: ReturnType<typeof entryQuoteState>, quote: Quote | null, stop: string | null) {
  if (!quote || !stop || quote.price > Number(stop)) return null;
  if (state === 'live') return '最近盤中報價已觸及停損；不保證以該價成交。';
  if (state !== 'delayed') return null;
  const at = new Intl.DateTimeFormat('zh-TW', { dateStyle:'short', timeStyle:'short', hourCycle:'h23', timeZone:'Asia/Taipei' }).format(quote.asOf * 1000);
  return '延遲報價已顯示觸及停損（' + at + ' 台北）；現況未確認。';
}
