import type { ITimeScaleApi, Time, UTCTimestamp } from 'lightweight-charts';
import type { Bar, BarResult, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, sessionDate, type MarketProfile } from '../market-data/MarketProfile';
import type { ViewRange } from './ChartPreferences';
import type { SessionCalendar } from './TimeMapper';

export type DateJumpResult =
  | { status: 'ok'; date: string; time: number; period?: '1W' | '1M' }
  | { status: 'outside'; first: string; last: string }
  | { status: 'invalid' | 'unavailable' | 'busy' };

function validDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const stamp = Date.parse(value + 'T00:00:00Z');
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === value;
}

function periodEnd(start: string, timeframe: '1W' | '1M') {
  const end = new Date(start);
  if (timeframe === '1W') end.setUTCDate(end.getUTCDate() + 6);
  else end.setUTCMonth(end.getUTCMonth() + 1, 0);
  return end.toISOString().slice(0, 10);
}

type Coverage = Pick<BarResult, 'archive' | 'normalization' | 'quote'>;

export function resolveChartDate(date: string, bars: readonly Pick<Bar, 'time'>[], timeframe: Timeframe,
  market: MarketProfile, calendar: SessionCalendar = 'regular', source?: Coverage | null): DateJumpResult {
  if (!validDate(date)) return { status: 'invalid' };
  if (!bars.length) return { status: 'unavailable' };

  // US daily/period candles may be stored at UTC midnight; converting those
  // buckets to New York would label them with the preceding date. Intraday
  // instants, by contrast, belong to the exchange's actual trading date.
  const period = timeframe === '1D' || timeframe === '1W' || timeframe === '1M';
  const day = (time: number) => calendar === 'continuous-utc' ? new Date(time * 1000).toISOString().slice(0, 10)
    : period ? calendarDate(time, market) : sessionDate(time, market);
  const first = day(bars[0]!.time), anchor = day(bars.at(-1)!.time);
  const aggregate = timeframe === '1W' || timeframe === '1M';
  let last = anchor;
  if (aggregate) {
    // A weekly/monthly timestamp identifies the bucket, not its last observation.
    // Never use retrieval time to extend an archive or a stale daily projection.
    const end = periodEnd(anchor, timeframe);
    const now = Date.now() / 1000;
    const today = calendar === 'continuous-utc' ? day(now) : sessionDate(now, market);
    const current = source?.normalization?.currentPeriod;
    const dates = [
      current?.timeframe === timeframe && current.periodStart === bars.at(-1)!.time && day(current.lastDailyTime),
      source?.archive?.lastDate,
      source?.quote?.asOf && day(source.quote.asOf),
    ].filter((value): value is string => typeof value === 'string' && value >= anchor && value <= end);
    // Native period-only history (e.g. demo) has no daily provenance.
    const through = dates.sort().at(-1) ?? end;
    last = today < through ? today : through;
  }
  if (date < first || date > last) return { status: 'outside', first, last };

  const bound = (predicate: (value: string) => boolean) => {
    let lo = 0, hi = bars.length;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (predicate(day(bars[mid]!.time))) hi = mid;
      else lo = mid + 1;
    }
    return lo;
  };
  const resolved = day(bars[bound(value => value > date) - 1]!.time);
  const time = bars[bound(value => value >= resolved)]!.time;
  if (aggregate && date <= periodEnd(resolved, timeframe)) return { status: 'ok', date: resolved, time, period: timeframe };
  return { status: 'ok', date: resolved, time };
}

export function centerDateRange(range: Pick<ViewRange, 'from' | 'to'>, index: number): ViewRange | null {
  if (![range.from, range.to, index].every(Number.isFinite) || range.from >= range.to) return null;
  const half = (range.to - range.from) / 2;
  return { from: index - half, to: index + half };
}

type DateTimeScale = Pick<ITimeScaleApi<Time>, 'timeToIndex' | 'getVisibleLogicalRange' | 'setVisibleLogicalRange'>;

export function applyChartDateRange(scale: DateTimeScale, time: number): boolean {
  const index = scale.timeToIndex(time as UTCTimestamp, false);
  const current = scale.getVisibleLogicalRange();
  const range = index !== null && current ? centerDateRange(current, index) : null;
  if (!range) return false;
  scale.setVisibleLogicalRange(range);
  return true;
}
