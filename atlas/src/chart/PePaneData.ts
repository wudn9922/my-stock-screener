import type { PePoint } from '../fundamentals/peRiver';
import type { MarketCalendarStore } from '../market-data/MarketCalendar';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, marketDateTime, type MarketProfile } from '../market-data/MarketProfile';
import { barEndTime } from '../market-data/MarketTiming';

const DAY = 86_400;
export const pePaneTimeframe = (timeframe: Timeframe): timeframe is '1D' | '1W' =>
  timeframe === '1D' || timeframe === '1W';

export interface PePanePoint {
  time: number;
  label: string;
  value: number;
}

/** Use only candle slots already in the chart. Never place a weekly close on Monday on the daily chart. */
export function alignPePane(
  samples: readonly Pick<PePoint, 'time' | 'pe'>[], bars: readonly Pick<Bar, 'time'>[],
  timeframe: '1D' | '1W', market: MarketProfile, asOf: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'>,
): PePanePoint[][] {
  const candleDates = new Map(bars.map(bar => [calendarDate(bar.time, market), bar.time]));
  const segments: PePanePoint[][] = [];
  let current: PePanePoint[] | undefined;
  let previousWeek = -Infinity;
  for (const sample of samples) {
    const monday = calendarDate(sample.time, market);
    const friday = calendarDate(sample.time + 4 * DAY, market);
    let date = friday;
    let close = barEndTime(sample.time, '1W', market);
    let hasCalendar = true;
    for (let offset = 4; offset >= 0; offset--) {
      const label = calendarDate(sample.time + offset * DAY, market);
      const session = calendar.sessionForDate(market.market, label);
      if (session === undefined) { hasCalendar = false; break; }
      if (session !== null) { date = label; close = session.close; break; }
      if (offset === 0) close = Infinity;
    }
    // The existing model evaluates EPS at the Friday boundary. A short week that closed
    // earlier could include an EPS release not yet public at that close; leave it blank.
    // Beyond calendar coverage, require an actual Friday candle as daily date evidence.
    const candle = candleDates.get(timeframe === '1D' ? date : monday);
    if (sample.pe === null || !Number.isFinite(sample.pe) || sample.pe <= 0 ||
        date !== friday || close < marketDateTime(friday, 0, market) || close > asOf || candle === undefined) {
      current = undefined;
      continue;
    }
    if (!current || sample.time - previousWeek > 8 * DAY) {
      current = [];
      segments.push(current);
    }
    previousWeek = sample.time;
    current.push({ time: candle, value: sample.pe, label: timeframe === '1W' && !hasCalendar ? `週起始 ${monday}` : date });
  }
  return segments;
}
