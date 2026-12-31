import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, calendarPeriodStart, type MarketProfile } from '../market-data/MarketProfile';
import type { ChartAction } from './CorporateEventRail';

interface Step { date: string; factor: number }

const scaled = (bar: Bar, factor: number): Bar => factor === 1 ? bar
  : { ...bar, open: bar.open * factor, high: bar.high * factor, low: bar.low * factor, close: bar.close * factor };

/** Cash paid per share on each ex-date. Splits are already in the prices; a same-day special adds up. */
function cashByDate(actions: readonly ChartAction[], market: MarketProfile) {
  const cash = new Map<string, number>();
  for (const { type, time, value } of actions) {
    if (type !== 'dividend' || !(value > 0)) continue;
    const date = calendarDate(time, market);
    cash.set(date, (cash.get(date) ?? 0) + value);
  }
  return cash;
}

/** One factor per ex-date, from the last close before it. An ex-date before or after the bars changes nothing. */
function steps(bars: readonly Bar[], cash: ReadonlyMap<string, number>, market: MarketProfile): Step[] {
  const dates = bars.map(bar => calendarDate(bar.time, market));
  return [...cash].flatMap(([date, amount]) => {
    const index = dates.findIndex(day => day >= date);
    const before = index > 0 ? bars[index - 1]!.close : 0;
    return before > amount ? [{ date, factor: 1 - amount / before }] : [];
  });
}

const factorBefore = (list: readonly Step[], date: string) =>
  list.reduce((product, step) => step.date > date ? product * step.factor : product, 1);

/** Every ex-date's factor for these bars; the same dates give the same factors on a day, week or month chart. */
function dividendSteps(bars: readonly Bar[], cash: ReadonlyMap<string, number>, timeframe: Timeframe, market: MarketProfile, daily: readonly Bar[]) {
  if (timeframe !== '1W' && timeframe !== '1M') return { list: steps(bars, cash, market), exact: [] as Step[] };
  const period = (time: number) => calendarPeriodStart(time, timeframe, market);
  const exact = steps(daily, cash, market);
  const known = new Set(exact.map(step => step.date));
  // Older than the daily history: the previous week's or month's close is the nearest price before the ex-date.
  const approximate = [...cash].flatMap(([date, amount]) => {
    if (known.has(date)) return [];
    const start = period(Date.parse(date + 'T12:00:00Z') / 1000);
    const index = bars.findIndex(bar => period(bar.time) >= start);
    const before = index > 0 ? bars[index - 1]!.close : 0;
    return before > amount ? [{ date, factor: 1 - amount / before }] : [];
  });
  return { list: [...exact, ...approximate], exact };
}

/** What a traded price at a given time is multiplied by in the restored view; null when nothing changes. */
export function dividendFactorAt(bars: readonly Bar[], actions: readonly ChartAction[], timeframe: Timeframe,
  market: MarketProfile, daily: readonly Bar[] = []): ((time: number) => number) | null {
  const { list } = dividendSteps(bars, cashByDate(actions, market), timeframe, market, daily);
  return list.length ? time => factorBefore(list, calendarDate(time, market)) : null;
}

/**
 * Display-only total-return candles: the latest bar keeps its traded price and earlier bars are lowered by
 * each later cash dividend, as Futu and TradingView do. Bar times, count and volumes never change, so the viewport,
 * the volume pane and every aligned pane stay in place. A week or month that contains an ex-date is rebuilt
 * from its daily bars; without them only the days after the ex-date's period open are exact.
 */
export function restoreDividends(
  bars: Bar[], actions: readonly ChartAction[], timeframe: Timeframe, market: MarketProfile, daily: readonly Bar[] = [],
): Bar[] {
  const cash = cashByDate(actions, market);
  if (!cash.size || !bars.length) return bars;
  const { list, exact } = dividendSteps(bars, cash, timeframe, market, daily);
  if (timeframe !== '1W' && timeframe !== '1M') {
    return list.length ? bars.map(bar => scaled(bar, factorBefore(list, calendarDate(bar.time, market)))) : bars;
  }
  const period = (time: number) => calendarPeriodStart(time, timeframe, market);
  const periodOf = new Map([...cash.keys()].map(date => [date, period(Date.parse(date + 'T12:00:00Z') / 1000)]));
  if (!list.length) return bars;
  const inside = new Set(exact.map(step => periodOf.get(step.date)!));
  const days = new Map<number, Bar[]>();
  for (const day of daily) {
    const start = period(day.time);
    if (inside.has(start)) days.set(start, [...(days.get(start) ?? []), scaled(day, factorBefore(list, calendarDate(day.time, market)))]);
  }
  return bars.map(bar => {
    const start = period(bar.time);
    const after = list.reduce((product, step) => periodOf.get(step.date)! > start ? product * step.factor : product, 1);
    const rows = days.get(start);
    if (!rows) return scaled(bar, after);
    const open = rows[0]!.open, close = bar.close * after;
    return { ...bar, open, close, high: Math.max(open, close, ...rows.map(row => row.high)), low: Math.min(open, close, ...rows.map(row => row.low)) };
  });
}
