import type { PePoint } from '../fundamentals/peRiver';
import type { MarketCalendarStore } from '../market-data/MarketCalendar';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, type MarketProfile } from '../market-data/MarketProfile';
import { barEndTime } from '../market-data/MarketTiming';

const DAY = 86_400;
export const pePaneTimeframe = (timeframe: Timeframe): timeframe is '1D' | '1W' =>
  timeframe === '1D' || timeframe === '1W';

/** A zero/missing-volume or archived no-trade placeholder cannot establish a Friday trade. */
export function tradedPeCandles(bars: readonly Bar[]): Bar[] {
  return bars.filter(bar => !bar.noTrade && !bar.volumeUnknown && bar.volume > 0);
}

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
  dailyEvidence: readonly Pick<Bar, 'time'>[] = [],
): PePanePoint[][] {
  const candleDates = new Map(bars.map(bar => [calendarDate(bar.time, market), bar.time]));
  const dailyDates = new Set(dailyEvidence.map(bar => calendarDate(bar.time, market)));
  const segments: PePanePoint[][] = [];
  let current: PePanePoint[] | undefined;
  let previousWeek = -Infinity;
  for (const sample of samples) {
    const monday = calendarDate(sample.time, market);
    const friday = calendarDate(sample.time + 4 * DAY, market);
    const session = calendar.sessionForDate(market.market, friday);
    const close = session?.close ?? barEndTime(sample.time, '1W', market);
    // Weekly buckets are stamped Monday, even when an instrument did not trade Friday.
    // Require an actual traded Friday in either timeframe. Otherwise the existing EPS
    // cutoff of Friday may refer to information from after the week's last transaction.
    const candle = candleDates.get(timeframe === '1D' ? friday : monday);
    const observedFriday = timeframe === '1D' ? candle !== undefined : dailyDates.has(friday);
    if (sample.pe === null || !Number.isFinite(sample.pe) || sample.pe <= 0 ||
        session === null || close > asOf || !observedFriday || candle === undefined) {
      current = undefined;
      continue;
    }
    if (!current || sample.time - previousWeek > 8 * DAY) {
      current = [];
      segments.push(current);
    }
    previousWeek = sample.time;
    current.push({ time: candle, value: sample.pe, label: friday });
  }
  return segments;
}

/** The native simple line paints an edge with the starting point's color. The
 * last point of each run therefore keeps its incoming line but no outgoing line
 * across missing weeks. Isolated real observations have no edge to draw. */
export function pePaneStrokes(segments: readonly (readonly PePanePoint[])[]) {
  const line: { time: number; value: number; color?: string }[] = [];
  const isolated: { time: number; value: number }[] = [];
  for (const segment of segments) {
    if (segment.length === 1) {
      const { time, value } = segment[0]!;
      isolated.push({ time, value });
    } else {
      segment.forEach(({ time, value }, index) => {
        line.push(index === segment.length - 1 ? { time, value, color: 'transparent' } : { time, value });
      });
    }
  }
  return { line, isolated };
}
