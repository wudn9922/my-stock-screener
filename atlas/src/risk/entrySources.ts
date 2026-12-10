import { drawingVisible, type Drawing } from '../drawing/DrawingModel';
import { sma } from '../indicators/MovingAverage';
import { ema } from '../indicators/ExponentialMovingAverage';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { LIVE_MAX_INTERVAL_MS, inRegularSession } from '../market-data/LiveQuotes';
import type { Quote, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import type { Strategy } from './entrySizing';

export function previousMA(symbol: string, result: BarResult | null, expectedDay: string | null, indicator: IndicatorInstance | undefined) {
  if (!expectedDay || !indicator || indicator.symbol !== symbol || indicator.scope.timeframe !== '1D' || (!['SMA', 'EMA'].includes(indicator.type) || !Number.isSafeInteger(indicator.period) || indicator.period < 1)
    || !result || result.cacheStatus === 'stale' || result.sourceStale || result.archive?.incomplete || result.priceBasis !== 'split-adjusted') return null;
  const profile = getMarketProfile(symbol);
  const bars = result.bars.filter(bar => calendarDate(bar.time, profile) <= expectedDay);
  const last = bars.at(-1);
  if (!last || last.noTrade || calendarDate(last.time, profile) !== expectedDay) return null;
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

/** A fetch timestamp does not make an old trade fresh. No feed here proves a security halt. */
export function entryQuoteState(symbol: string, quote: Quote | null, nowMs: number, latestCompletedDate?: string | null) {
  if (!quote || quote.symbol !== symbol || !Number.isFinite(quote.price) || quote.price <= 0 ||
      !Number.isFinite(quote.asOf) || quote.asOf <= 0 || quote.asOf * 1000 > nowMs) return 'unknown';
  if (quote.cacheStatus === 'stale') return 'stale';
  if (quote.dataState === 'simulated') return 'unknown';
  const open = inRegularSession(getMarketProfile(symbol), nowMs, 0);
  if (open && nowMs - quote.asOf * 1000 > LIVE_MAX_INTERVAL_MS) return 'stale';
  if (!open) {
    if (latestCompletedDate && sessionDate(quote.asOf, getMarketProfile(symbol)) < latestCompletedDate) return 'stale';
    return latestCompletedDate ? 'closed' : 'unknown';
  }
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
