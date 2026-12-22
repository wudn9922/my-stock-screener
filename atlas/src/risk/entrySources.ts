import { defaultMovingAverage } from '../app/defaultMovingAverage';
import { drawingVisible, type Drawing } from '../drawing/DrawingModel';
import { sma } from '../indicators/MovingAverage';
import { ema } from '../indicators/ExponentialMovingAverage';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { LIVE_MAX_INTERVAL_MS, inRegularSession } from '../market-data/LiveQuotes';
import type { Bar, Quote, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
import { closedMarketDates } from '../market-data/MarketClosures';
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

const CLOSE_SETTLE_SEC = 30 * 60, MAX_BAR_AGE_DAYS = 14;
/**
 * Daily bars whose session has finished, oldest first, with the date of the last one. Old or partially
 * stale sources are allowed (the screen shows the date); a bar that may still be forming never is.
 * `tooOld` marks history that says nothing about today's price (long halt, dead source).
 */
export function completedDailyBars(symbol: string, result: BarResult | null, completed: CompletedEntrySession | null, nowMs: number): { bars: Bar[]; day: string; tooOld: boolean } | null {
  if (!result || result.dataState === 'simulated' || result.priceBasis !== 'split-adjusted') return null;
  const profile = getMarketProfile(symbol), today = sessionDate(nowMs / 1000, profile);
  const dayOf = (bar: Bar) => calendarDate(bar.time, profile);
  const bars = result.bars.filter(bar => completed ? dayOf(bar) <= completed.day : dayOf(bar) < today);
  const finished = (day: string) => {
    if (result.archive && result.archive.status !== 'split' && result.archive.lastDate >= day) return true;
    const latest = day === completed?.day;
    const close = latest && entryCloseReference(symbol, result.quote ?? null, nowMs, completed);
    if (close) return Math.abs(close.price - bars.at(-1)!.close) < .005;
    if (result.asOf === undefined) return !latest;
    return result.asOf >= (latest ? completed.closesAt : marketDateTime(day, profile.sessionCloseMinutes, profile)) + CLOSE_SETTLE_SEC;
  };
  if (bars.length && !finished(dayOf(bars.at(-1)!))) bars.pop();
  const last = bars.at(-1);
  return last ? { bars, day: dayOf(last), tooOld: Date.parse(completed?.day ?? today) - Date.parse(dayOf(last)) > MAX_BAR_AGE_DAYS * 86_400_000 } : null;
}
/** Last value of a daily SMA/EMA over completed bars. */
export function lastMovingAverage(bars: readonly Bar[], indicator: IndicatorInstance | undefined) {
  if (!indicator || indicator.scope.timeframe !== '1D' || !['SMA', 'EMA'].includes(indicator.type)
    || !Number.isSafeInteger(indicator.period) || indicator.period < 1) return null;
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
/** With several drawn levels, the one just under the entry is the one that supports it. */
export function nearestLevelBelow(levels: readonly { price: number }[], entry: number): number | null {
  const below = levels.filter(l => l.price < entry).map(l => l.price);
  return below.length ? Math.max(...below) : null;
}

export interface CompletedEntrySession { day: string; closesAt: number }
/** Latest finished session. Call after `marketCalendar.ensure`; null when the calendar does not cover the date. */
export function latestCompletedSession(symbol: string, nowMs: number): CompletedEntrySession | null {
  const market = getMarketProfile(symbol);
  return marketCalendar.recentSessions(market.market, sessionDate(nowMs / 1000, market), 4, closedMarketDates(symbol)).flatMap(day => {
    const session = marketCalendar.session(market, marketDateTime(day, 720, market) * 1000);
    return session && session.close <= nowMs / 1000 ? [{ day, closesAt: session.close }] : [];
  }).at(-1) ?? null;
}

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

export interface EntryReference { price: string; label: string; asOf: number | null; day: string | null }
/** The price a plan starts from: this session's quote, else the confirmed close, else the last completed daily close. */
export function entryReference(symbol: string, quote: Quote | null, nowMs: number, completed: CompletedEntrySession | null,
  daily: BarResult | null, history: { bars: readonly Bar[]; day: string } | null): EntryReference | null {
  const state = entryQuoteState(symbol, quote, nowMs, completed, daily), profile = getMarketProfile(symbol);
  const text = (price: number) => String(Number(price.toFixed(price < 1 ? 4 : 2)));
  // An older print of the running session is still nearer than yesterday's close; its time is shown.
  const earlier = state === 'stale' && quote && quote.cacheStatus !== 'stale' && quote.dataState !== 'simulated'
    && inRegularSession(profile, nowMs, 0) && inRegularSession(profile, quote.asOf * 1000, 0)
    && sessionDate(quote.asOf, profile) === sessionDate(nowMs / 1000, profile);
  if (quote && (state === 'live' || state === 'delayed' || earlier))
    return { price: text(quote.price), label: state === 'live' ? '即時報價' : state === 'delayed' ? '延遲報價' : '較早的報價', asOf: quote.asOf, day: null };
  const close = state === 'closed' && entryCloseReference(symbol, quote, nowMs, completed, daily);
  if (close) return { price: text(close.price), label: '收盤價', asOf: null, day: completed!.day };
  const last = history?.bars.at(-1);
  return last && last.close > 0 ? { price: text(last.close), label: '收盤價', asOf: null, day: history!.day } : null;
}

/** A delayed observation can document a past touch, never the current execution state. */
export function observedStopTouch(state: ReturnType<typeof entryQuoteState>, quote: Quote | null, stop: string | null) {
  if (!quote || !stop || quote.price > Number(stop)) return null;
  if (state === 'live') return '最近盤中報價已觸及停損；不保證以該價成交。';
  if (state !== 'delayed') return null;
  const at = new Intl.DateTimeFormat('zh-TW', { dateStyle:'short', timeStyle:'short', hourCycle:'h23', timeZone:'Asia/Taipei' }).format(quote.asOf * 1000);
  return '延遲報價已顯示觸及停損（' + at + ' 台北）；現況未確認。';
}
