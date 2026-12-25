import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, type MarketProfile } from '../market-data/MarketProfile';
export { peObservationTime } from '../market-data/peSessionTiming';

export type PeTimeframe = '1D' | '1W' | '1M';
export const pePaneTimeframe = (timeframe: Timeframe): timeframe is PeTimeframe =>
  timeframe === '1D' || timeframe === '1W' || timeframe === '1M';

/** A zero/missing-volume or archived no-trade placeholder is not a traded close. */
export function tradedPeCandles(bars: readonly Bar[]): Bar[] {
  return bars.filter(bar => !bar.noTrade && !bar.volumeUnknown && bar.volume > 0);
}

export interface PePanePoint {
  time: number;
  label: string;
  value: number;
}

/**
 * One P/E per traded candle, joined across holidays and missing days. The line only
 * breaks where the P/E itself is not meaningful (loss, no published EPS, outlier).
 */
export function pePaneSegments(
  points: readonly { time: number; pe: number | null }[], timeframe: PeTimeframe, market: MarketProfile,
): PePanePoint[][] {
  const segments: PePanePoint[][] = [];
  let current: PePanePoint[] | undefined;
  for (const { time, pe } of points) {
    if (pe === null || !Number.isFinite(pe) || pe <= 0) {
      current = undefined;
      continue;
    }
    if (!current) {
      current = [];
      segments.push(current);
    }
    const day = calendarDate(time, market);
    current.push({ time, value: pe, label: timeframe === '1M' ? `${day.slice(0, 7)} 當月` : timeframe === '1W' ? `${day} 當週` : day });
  }
  return segments;
}

/** The native simple line paints an edge with the starting point's color. The
 * last point of each run therefore keeps its incoming line but no outgoing line
 * across a loss or missing-EPS stretch. Isolated observations have no edge to draw. */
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
