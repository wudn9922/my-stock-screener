import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';

export const DEFAULT_MA_RETURN_MIN_PERCENT = 1;

export interface MaReturnExcursion {
  startTime: number;
  peakTime: number;
  returnTime: number;
  distance: number;
}

type CloseBar = Pick<Bar, 'time' | 'close'> & Partial<Pick<Bar, 'open' | 'high' | 'low'>>;

/** An already closed candle whose body stayed on one side but wick strictly pierced the MA.
 * No prior candle or inferred intrabar OHLC path is needed; a touch/body crossing is not a wick return. */
export function wickReturn(bar: CloseBar, ma: number | null | undefined): MaReturnExcursion | null {
  const { open, high, low, close, time } = bar;
  if (ma == null || open == null || high == null || low == null ||
      ![ma, open, high, low, close].every(n => Number.isFinite(n) && n > 0) ||
      high < Math.max(open, close) || low > Math.min(open, close)) return null;
  const extreme = Math.max(open, close) < ma && high > ma ? high
    : Math.min(open, close) > ma && low < ma ? low : null;
  return extreme === null ? null : { startTime: time, peakTime: time, returnTime: time, distance: (extreme - ma) / ma * 100 };
}
type OpenExcursion = Omit<MaReturnExcursion, 'returnTime'>;

/** Every strict opposite-side run with an observed entry AND return. Equality is neutral. */
export function maReturnExcursions(
  bars: readonly CloseBar[],
  valueAt: (time: number) => number | null | undefined,
  gapBefore: ReadonlySet<number> = new Set(),
): MaReturnExcursion[] {
  const events: MaReturnExcursion[] = [];
  let side = 0;
  let open: OpenExcursion | null = null;
  for (const bar of bars) {
    if (gapBefore.has(bar.time)) { side = 0; open = null; }
    const ma = valueAt(bar.time);
    if (ma == null || !Number.isFinite(ma) || ma <= 0 || !Number.isFinite(bar.close) || bar.close <= 0) {
      side = 0; open = null;
      continue;
    }
    const distance = (bar.close / ma - 1) * 100;
    if (!Number.isFinite(distance)) { side = 0; open = null; continue; }
    const nextSide = Math.sign(bar.close - ma);
    if (nextSide === 0) continue;
    if (side !== 0 && side !== nextSide) {
      if (open) events.push({ ...open, returnTime: bar.time });
      // The return bar is also the entry of the next opposite-side run.
      open = { startTime: bar.time, peakTime: bar.time, distance };
    } else if (open && Math.abs(distance) > Math.abs(open.distance)) {
      open.peakTime = bar.time;
      open.distance = distance;
    }
    side = nextSide;
  }
  return events;
}

export interface MaReturnEvent extends MaReturnExcursion {
  kind: 'close' | 'wick';
  indicatorId: string;
  label: string;
  color: string;
}

export function collectMaReturnEvents(
  bars: readonly CloseBar[],
  indicators: readonly IndicatorInstance[],
  symbol: string,
  timeframe: Timeframe,
  valueAt: (id: string, time: number) => number | null | undefined,
  gapBefore: ReadonlySet<number> = new Set(),
): MaReturnEvent[] {
  const active = indicators.filter(i => i.symbol === symbol && i.visible &&
    (i.type === 'SMA' || i.type === 'EMA') && (!i.scope.timeframe || i.scope.timeframe === timeframe));
  const names = active.map(i => `${i.type} ${i.period} ${i.source.toUpperCase()}`);
  return active.flatMap((i, index) => {
    const name = names[index];
    const label = names.filter(n => n === name).length > 1
      ? `${name} #${names.slice(0, index + 1).filter(n => n === name).length}` : name;
    const meta = { indicatorId: i.id, label, color: i.color };
    const closes = maReturnExcursions(bars, time => valueAt(i.id, time), gapBefore)
      .map(event => ({ ...event, ...meta, kind: 'close' as const }));
    const wicks = bars.flatMap(bar => {
      const event = wickReturn(bar, valueAt(i.id, bar.time));
      return event ? [{ ...event, ...meta, kind: 'wick' as const }] : [];
    });
    return [...closes, ...wicks];
  }).sort((a, b) => a.peakTime - b.peakTime);
}

/** Keep an exactly-on-the-boundary percentage despite binary rounding of price arithmetic. */
export function visibleReturnDistance(distance: number, min = DEFAULT_MA_RETURN_MIN_PERCENT) {
  return Math.abs(distance) + 32 * Number.EPSILON * Math.max(1, Math.abs(distance), min) >= min;
}

export function formatMaReturnDistance(distance: number): string {
  return `${distance >= 0 ? '+' : ''}${distance.toFixed(2)}%`;
}
