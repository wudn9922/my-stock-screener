import { Money } from '../holdings/model';
import { averageTrueRange } from '../indicators/AverageTrueRange';
import type { Bar } from '../market-data/MarketDataProvider';
import { percent, positive, stopAtTick, type Price, type Side, type TickRule } from './entrySizing';

/**
 * Automatic stop. Rules are tried in this order; the first usable one wins:
 *  1. breakout  entry above the high of the 20 sessions before the latest 3 → that high −1.5%
 *  2. ma        entry at or above the MA, stop within `distancePct` (6%)    → MA −1.5%
 *  3. swingLow  latest unbroken swing low (2 higher lows each side, 60 days) → that low
 *  4. boxBottom lowest low of the last 20 sessions                         → that low
 *  5. atr       entry − 2 × ATR(14)
 * Rules 1–4 are skipped when the stop is unreasonably near (< 1% or < 0.5 ATR) or far (> 10% and > 2 ATR).
 * A short entry mirrors every rule: below the 20-session low, at or under the MA, swing high, 20-session high, entry + 2 × ATR.
 */
export const AUTO_STOP = {
  boxDays: 20, breakoutDays: 3, swingDays: 60, swingWing: 2, buffer: '0.985', shortBuffer: '1.015',
  atrPeriod: 14, atrMultiple: 2, minPct: 1, minAtr: 0.5, maxPct: 10, maxAtr: 2, maDistancePct: '6',
} as const;

export type AutoStopRule = 'breakout' | 'ma' | 'swingLow' | 'boxBottom' | 'atr';
export interface StopLevels { breakout: number | null; swingLow: number | null; boxBottom: number | null; atr: number | null }

function swingLow(bars: readonly Bar[], entry: number): number | null {
  const { swingDays, swingWing: wing } = AUTO_STOP;
  let laterLow = Infinity;
  for (let i = bars.length - 1; i >= Math.max(wing, bars.length - swingDays); i--) {
    const low = bars[i]!.low;
    const pivot = i + wing < bars.length && Array.from({ length: wing }, (_, k) => k + 1)
      .every(k => bars[i - k]!.low > low && bars[i + k]!.low > low);
    if (pivot && low < entry && low <= laterLow) return low;
    laterLow = Math.min(laterLow, low);
  }
  return null;
}

/** Candidate price levels from completed daily bars, oldest first. For a short, each is the mirrored level (low ↔ high). */
export function stopLevels(history: readonly Bar[], entry: number, side: Side = 'long'): StopLevels {
  if (side === 'short') {
    const flipped = history.map(bar => ({ ...bar, open: -bar.open, high: -bar.low, low: -bar.high, close: -bar.close }));
    const { atr, ...levels } = stopLevels(flipped, -entry), back = (level: number | null) => level === null ? null : -level;
    return { breakout: back(levels.breakout), swingLow: back(levels.swingLow), boxBottom: back(levels.boxBottom), atr };
  }
  // A Taiwan no-trade placeholder repeats the old close; it is neither a real low nor a real range.
  const bars = history.filter(bar => !bar.noTrade);
  const { boxDays, breakoutDays, atrPeriod } = AUTO_STOP;
  const box = bars.slice(-boxDays), before = bars.slice(0, -breakoutDays).slice(-boxDays);
  return {
    breakout: before.length === boxDays ? Math.max(...before.map(b => b.high)) : null,
    swingLow: swingLow(bars, entry),
    boxBottom: box.length === boxDays ? Math.min(...box.map(b => b.low)) : null,
    atr: averageTrueRange(bars, atrPeriod),
  };
}

export interface AutoStopOptions {
  entry: Price;
  tickRule: TickRule;
  side?: Side;
  /** Latest completed value of the owner's MA for this symbol (or the chart default). */
  ma?: { value: number; label: string } | null;
  distancePct?: Price;
  /** Levels the owner drew on this symbol; each replaces the computed level of the same rule. */
  drawn?: { breakout?: number | null; swingLow?: number | null; boxBottom?: number | null };
}
export type AutoStop = { ok: false; reason: string }
  | { ok: true; rule: AutoStopRule; price: string; level: number; reason: string; distancePct: string };

/** Pure: pass completed bars only (oldest first); the caller drops any unfinished bar. */
export function autoStop(bars: readonly Bar[], { entry, tickRule, side = 'long', ma, distancePct = AUTO_STOP.maDistancePct, drawn = {} }: AutoStopOptions): AutoStop {
  const price = positive(entry), short = side === 'short';
  if (!price) return { ok: false, reason: '請輸入有效的進場價。' };
  const levels = stopLevels(bars, price.toNumber(), side), { atr } = levels;
  const distance = (stop: typeof price) => (short ? stop.minus(price) : price.minus(stop)).div(price).times(100);
  const atrPct = atr === null ? 0 : atr / price.toNumber() * 100;
  const nearest = Math.max(AUTO_STOP.minPct, AUTO_STOP.minAtr * atrPct), farthest = Math.max(AUTO_STOP.maxPct, AUTO_STOP.maxAtr * atrPct);
  const maLimit = percent(distancePct, true)?.times(100);
  const candidates: { rule: AutoStopRule; level: number | null | undefined; buffered: boolean; reason: string }[] = [
    { rule: 'breakout', level: drawn.breakout ?? levels.breakout, buffered: true, reason: short ? '剛跌破前 20 日低點，設在上方 1.5%'
      : drawn.breakout ? '剛突破圖上箱頂，設在下方 1.5%' : '剛突破前 20 日高點，設在下方 1.5%' },
    { rule: 'ma', level: ma?.value, buffered: true, reason: short ? `在 ${ma?.label} 之下，設在均線上方 1.5%` : `站上 ${ma?.label}，設在均線下方 1.5%` },
    { rule: 'swingLow', level: drawn.swingLow ?? levels.swingLow, buffered: false, reason: short ? '最近的波段高點' : drawn.swingLow ? '圖上水平線' : '最近的波段低點' },
    { rule: 'boxBottom', level: drawn.boxBottom ?? levels.boxBottom, buffered: false, reason: short ? '近 20 日最高價' : drawn.boxBottom ? '圖上箱底' : '近 20 日最低價' },
  ];
  for (const { rule, level, buffered, reason } of candidates) {
    if (level == null || !Number.isFinite(level) || level <= 0) continue;
    // Strictly above for a breakout; touching the MA still counts as holding it.
    const beyond = distance(new Money(level));
    if (rule === 'ma' ? beyond.lt(0) : beyond.lte(0)) continue;
    const stop = stopAtTick(new Money(level).times(!buffered ? 1 : short ? AUTO_STOP.shortBuffer : AUTO_STOP.buffer), tickRule), away = distance(stop);
    if (stop.lte(0) || away.lt(nearest) || away.gt(farthest) || (rule === 'ma' && !(maLimit && away.lte(maLimit)))) continue;
    return { ok: true, rule, price: stop.toString(), level, reason, distancePct: away.toString() };
  }
  const stop = atr === null || atr <= 0 ? null : stopAtTick(price.plus(new Money(atr).times(short ? AUTO_STOP.atrMultiple : -AUTO_STOP.atrMultiple)), tickRule);
  if (atr === null || !stop || stop.lte(0) || distance(stop).lte(0)) return { ok: false, reason: '日 K 資料不足，請自己輸入停損價。' };
  return { ok: true, rule: 'atr', price: stop.toString(), level: atr, reason: `進場價${short ? '加' : '減'} 2 倍 ATR（14 日平均波動）`, distancePct: distance(stop).toString() };
}
