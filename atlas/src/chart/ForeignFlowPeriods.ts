import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';

export type FlowTimeframe = '1D' | '1W' | '1M';
export const flowPaneTimeframe = (timeframe: Timeframe): timeframe is FlowTimeframe =>
  timeframe === '1D' || timeframe === '1W' || timeframe === '1M';
export const FLOW_UNIT: Record<FlowTimeframe, string> = { '1D': '日', '1W': '週', '1M': '月' };

const DAY = 86_400_000;
const isoDay = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const weekday = (day: string) => (new Date(day).getUTCDay() + 6) % 7;

/** First calendar day of the candle that owns a published session date: that day, its Monday, or the 1st.
 * Same rule as calendarPeriodStart, which stamps every Taiwan week and month candle. */
export function flowPeriodStart(date: string, timeframe: FlowTimeframe): string {
  if (timeframe === '1D') return date;
  return timeframe === '1M' ? date.slice(0, 8) + '01' : isoDay(Date.parse(date) - weekday(date) * DAY);
}

function weekdaysIn(start: string, timeframe: FlowTimeframe): string[] {
  const from = new Date(start);
  const length = timeframe === '1W' ? 5 : new Date(Date.UTC(from.getUTCFullYear(), from.getUTCMonth() + 1, 0)).getUTCDate();
  return Array.from({ length }, (_, i) => isoDay(from.getTime() + i * DAY)).filter(day => weekday(day) < 5);
}

export interface FlowPoint {
  time: number;
  /** The daily session, or the last published session inside this week/month (its start when there is none). */
  date: string;
  /** Candle date as read by a person: a day, the week's Monday, or YYYY-MM. */
  label: string;
  /** Net shares; undefined when nothing was published for this candle. */
  value?: number;
  /** Why a week/month sum is not a full one; empty when it covers every trading day. */
  note: string;
}

/**
 * Net shares per candle. A week/month adds up the published days inside it, each day in exactly one candle.
 * `closed` tells which weekdays the exchange did not open; any other weekday without a record is reported in `note`.
 */
export function foreignFlowPoints(bars: readonly Pick<Bar, 'time'>[], shares: ReadonlyMap<string, number>, symbol: string,
  timeframe: FlowTimeframe, closed: (date: string) => boolean = () => false): FlowPoint[] {
  const market = getMarketProfile(symbol);
  if (timeframe === '1D') return bars.map(({ time }) => {
    const date = sessionDate(time, market);
    return { time, date, label: date, value: shares.get(date), note: '' };
  });
  const dates = [...shares.keys()].sort();
  const first = dates[0]!, last = dates.at(-1)!;
  const periods = new Map<string, string[]>();
  for (const date of dates) {
    const start = flowPeriodStart(date, timeframe);
    periods.set(start, [...periods.get(start) ?? [], date]);
  }
  const monthDay = (date: string) => date.slice(5).replace('-', '/');
  return bars.map(({ time }) => {
    const start = flowPeriodStart(sessionDate(time, market), timeframe);
    const label = timeframe === '1M' ? start.slice(0, 7) : start;
    const days = periods.get(start);
    if (!days) return { time, date: start, label, note: '' };
    const missing = weekdaysIn(start, timeframe).filter(day => !shares.has(day) && !closed(day));
    const inside = missing.filter(day => day > first && day < last).length;
    const note = [
      missing.some(day => day < first) && `僅 ${monthDay(first)} 起`,
      inside > 0 && `${inside} 日無紀錄`,
      missing.some(day => day > last) && `至 ${monthDay(last)}`,
    ].filter(Boolean).join('、');
    return { time, date: days.at(-1)!, label, value: days.reduce((sum, day) => sum + shares.get(day)!, 0), note };
  });
}
