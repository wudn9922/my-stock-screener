import { defaultMovingAverage } from '../app/defaultMovingAverage';
import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { autoStop, stopLevels } from '../risk/autoStop';
import type { TickRule } from '../risk/entrySizing';
import { completedDailyBars, lastMovingAverage, type CompletedEntrySession } from '../risk/entrySources';
import { Money, valueHolding, type Holding, type HoldingQuote } from './model';

export const SWING_NEAR = { pct: 2, atr: 0.5 } as const;
export type SwingState = 'broken' | 'near' | 'locked' | 'normal';
export const swingStateLabels: Record<SwingState, string> = { broken: '已跌破', near: '接近停損', locked: '鎖住獲利', normal: '正常' };

export type SwingLevels = { ok: false; reason: string } | {
  ok: true; stop: string; reason: string; atr: number; close: number; day: string;
  /** The latest completed close is below the stop that applied before that session; `stop` is then that stop. */
  broken: boolean;
  /** A later session has finished but its bar is not available yet. */
  behind: boolean;
};

const missing = (reason: string) => ({ ok: false, reason }) as const;

/** The stop suggested after the last of these completed bars, using its close as the entry. */
function stopAfter(symbol: string, bars: readonly Bar[], tickRule: TickRule) {
  const indicator = defaultMovingAverage(symbol, '1D'), value = lastMovingAverage(bars, indicator);
  const stop = autoStop(bars, { entry: bars.at(-1)?.close ?? null, tickRule, ma: value ? { value, label: `${indicator.type} ${indicator.period}` } : null });
  return stop.ok ? { price: stop.price, reason: stop.rule === 'atr' ? '收盤價減 2 倍 ATR（14 日平均波動）' : stop.reason } : null;
}

/** Per symbol. Completed bars only, so a live quote never moves the stop. */
export function swingLevels(symbol: string, result: BarResult | null, completed: CompletedEntrySession | null, nowMs: number, tickRule: TickRule): SwingLevels {
  if (!result) return missing('日 K 讀取失敗，請稍後再打開');
  if (result.dataState === 'simulated') return missing('只有模擬日 K，不計算');
  if (result.priceBasis !== 'split-adjusted') return missing('日 K 未確認已還原分割，不計算');
  const history = completedDailyBars(symbol, result, completed, nowMs);
  if (!history) return missing('沒有可用的日 K');
  if (history.tooOld) return missing(`日 K 只到 ${history.day.replaceAll('-', '/')}，資料太舊`);
  const { bars, day } = history, close = bars.at(-1)!.close;
  const current = stopAfter(symbol, bars, tickRule), previous = stopAfter(symbol, bars.slice(0, -1), tickRule), { atr } = stopLevels(bars, close);
  if (!current || !previous || atr === null) return missing('日 K 資料不足');
  const broken = new Money(close).lt(previous.price);
  return { ok: true, stop: (broken ? previous : current).price, reason: (broken ? previous : current).reason, atr, close, day, broken,
    behind: !!completed && day < completed.day };
}

export type SwingCheck = { ok: false; reason: string } | {
  ok: true; state: SwingState; price: string; /** Set when the price is the last completed close, not the page quote. */ priceDay: string | null;
  stop: string; reason: string; distancePct: string; profit: string | null; profitPct: string | null; notes: string[];
};

/** Per holding: where the price is against the stop, and the gross result of selling everything at it. */
export function swingCheck(holding: Holding, quote: HoldingQuote | undefined, levels: SwingLevels): SwingCheck {
  if (!levels.ok) return levels;
  const quoteDay = quote && (quote.asOf.length > 10 ? sessionDate(Date.parse(quote.asOf) / 1000, getMarketProfile(holding.symbol)) : quote.asOf);
  const quoted = quote && quoteDay! >= levels.day && new Money(quote.price).gt(0) ? quote.price : null;
  const price = new Money(quoted ?? levels.close), gap = price.minus(levels.stop), distancePct = gap.div(price).times(100);
  const result = valueHolding(holding, { price: levels.stop, previous: null, asOf: levels.day, source: '' });
  const state: SwingState = levels.broken ? 'broken'
    : distancePct.lte(SWING_NEAR.pct) || gap.lte(new Money(levels.atr).times(SWING_NEAR.atr)) ? 'near'
      : new Money(levels.stop).gte(holding.averageCost) ? 'locked' : 'normal';
  const shortDay = levels.day.slice(5).replace('-', '/');
  return {
    ok: true, state, price: price.toString(), priceDay: quoted === null ? levels.day : null, stop: levels.stop, reason: levels.reason,
    distancePct: distancePct.toString(), profit: result.profit, profitPct: result.percent,
    notes: [
      ...(levels.broken ? [`${shortDay} 收盤已低於前一日的停損價`] : gap.lte(0) ? ['現價已到停損價，收盤還沒確認'] : []),
      ...(levels.behind ? [`日 K 只到 ${shortDay}，之後的收盤還沒納入`] : []),
    ],
  };
}

const ORDER: Record<SwingState, number> = { broken: 0, near: 1, locked: 2, normal: 2 };
/** Broken, near, then the rest by distance; rows without a result go last. */
export function sortSwing<T extends { check: SwingCheck | null }>(rows: readonly T[]): T[] {
  const rank = ({ check }: T) => check?.ok ? ORDER[check.state] : 3;
  return [...rows].sort((a, b) => rank(a) - rank(b)
    || (a.check?.ok && b.check?.ok ? new Money(a.check.distancePct).cmp(b.check.distancePct) : 0));
}
