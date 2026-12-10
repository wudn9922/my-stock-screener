import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';

export const DEFAULT_MA_RETURN_MIN_PERCENT = 1;

export interface MaReturnExcursion {
  startTime: number;
  peakTime: number;
  returnTime: number;
  distance: number;
  price: number;
  side: 'above' | 'below';
}

type Candle = Pick<Bar, 'time' | 'open' | 'high' | 'low' | 'close'>;
type CloseBar = Pick<Candle, 'time' | 'close'> & Partial<Pick<Candle, 'open' | 'high' | 'low'>>;
type OpenExcursion = Omit<MaReturnExcursion, 'returnTime' | 'distance'> & { ma: number };

function validCandle(bar: CloseBar): bar is Candle {
  const { open, high, low, close, time } = bar;
  return open != null && high != null && low != null && Number.isFinite(time) &&
    [open, high, low, close].every(n => Number.isFinite(n) && n > 0) &&
    high >= Math.max(open, close) && low <= Math.min(open, close);
}

function validMa(ma: number | null | undefined): ma is number {
  return ma != null && Number.isFinite(ma) && ma > 0;
}

function finish({ ma, ...open }: OpenExcursion, returnTime: number): MaReturnExcursion | null {
  const distance = (open.price - ma) / ma * 100;
  return Number.isFinite(distance) ? { ...open, returnTime, distance } : null;
}

/** An already closed candle whose body stayed on one side but wick strictly pierced the MA.
 * No prior candle or inferred intrabar OHLC path is needed; a touch/body crossing is not a wick return. */
export function wickReturn(bar: CloseBar, ma: number | null | undefined): MaReturnExcursion | null {
  if (!validMa(ma) || !validCandle(bar)) return null;
  const { open, high, low, close, time } = bar;
  const side = Math.max(open, close) < ma && high > ma ? 'above'
    : Math.min(open, close) > ma && low < ma ? 'below' : null;
  return side === null ? null : finish({ startTime: time, peakTime: time, price: side === 'above' ? high : low, side, ma }, time);
}

/** Strict close crossings establish and confirm runs. Equal closes can contribute a
 * high/low inside an open run but never open or close one. Use the winning bar's own MA. */
export function maReturnExcursions(
  bars: readonly CloseBar[],
  valueAt: (time: number) => number | null | undefined,
  gapBefore: ReadonlySet<number> = new Set(),
): MaReturnExcursion[] {
  const events: MaReturnExcursion[] = [];
  let side: OpenExcursion['side'] | null = null;
  let open: OpenExcursion | null = null;
  for (const bar of bars) {
    if (gapBefore.has(bar.time)) { side = null; open = null; }
    const ma = valueAt(bar.time);
    if (!validMa(ma) || !validCandle(bar)) {
      side = null; open = null;
      continue;
    }
    const nextSide = bar.close === ma ? null : bar.close > ma ? 'above' : 'below';
    if (nextSide && side && side !== nextSide) {
      if (open) {
        const event = finish(open, bar.time);
        if (event) events.push(event);
      }
      // The return bar belongs to the next run only.
      const price = nextSide === 'above' ? bar.high : bar.low;
      open = { startTime: bar.time, peakTime: bar.time, price, side: nextSide, ma };
    } else if (open) {
      const price: number = open.side === 'above' ? bar.high : bar.low;
      if (open.side === 'above' ? price > open.price : price < open.price) {
        open = { startTime: open.startTime, peakTime: bar.time, price, side: open.side, ma };
      }
    }
    if (nextSide) side = nextSide;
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
