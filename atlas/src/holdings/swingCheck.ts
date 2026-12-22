import { defaultMovingAverage } from '../app/defaultMovingAverage';
import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { autoStop, stopLevels } from '../risk/autoStop';
import type { TickRule } from '../risk/entrySizing';
import { completedDailyBars, lastMovingAverage, type CompletedEntrySession } from '../risk/entrySources';
import { Money, valueHolding, type Holding, type HoldingQuote } from './model';

export const SWING_NEAR = { pct: 2, atr: 0.5 } as const;
/** Completed sessions replayed to find the stop in force; anything earlier is forgotten. */
export const SWING_SESSIONS = 20;
export type SwingState = 'broken' | 'near' | 'locked' | 'normal';
export const swingStateLabels: Record<SwingState, string> = { broken: '已跌破', near: '接近停損', locked: '鎖住獲利', normal: '正常' };

export type SwingLevels = { ok: false; reason: string } | {
  ok: true; stop: string; reason: string; atr: number; close: number; day: string;
  /** Session whose close set `stop`. */
  since: string;
  /** Session that closed below `stop`, while no later close has come back to it. */
  brokenOn: string | null;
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

interface StopInForce { price: string; reason: string; since: string; brokenOn: string | null }
/** The stop only moves up; a close below it freezes it until a later close is back at or above it. */
function replayStop(symbol: string, bars: readonly Bar[], tickRule: TickRule): StopInForce | null {
  const profile = getMarketProfile(symbol);
  let active = null as StopInForce | null;
  for (let end = Math.max(1, bars.length - SWING_SESSIONS + 1); end <= bars.length; end++) {
    const last = bars[end - 1]!, day = calendarDate(last.time, profile);
    const held: StopInForce | null = active;
    if (held && new Money(last.close).lt(held.price)) {
      active = { ...held, brokenOn: held.brokenOn ?? day };
      continue;
    }
    const own = stopAfter(symbol, bars.slice(0, end), tickRule);
    if (own && (!held || held.brokenOn || new Money(own.price).gte(held.price))) active = { ...own, since: day, brokenOn: null };
    else if (held) active = { ...held, brokenOn: null };
  }
  return active;
}

type Replay = { stop: StopInForce; atr: number } | null;
/** Completed bars of one result are always a prefix of it, so their count identifies the input. */
const replays = new WeakMap<BarResult, { key: string; replay: Replay }>();
function cachedReplay(symbol: string, result: BarResult, bars: readonly Bar[], tickRule: TickRule): Replay {
  const key = `${symbol}|${bars.length}|${tickRule}`, cached = replays.get(result);
  if (cached?.key === key) return cached.replay;
  const complete = stopAfter(symbol, bars, tickRule) && stopAfter(symbol, bars.slice(0, -1), tickRule);
  const stop = complete ? replayStop(symbol, bars, tickRule) : null, { atr } = stopLevels(bars, bars.at(-1)!.close);
  const replay = stop && atr !== null ? { stop, atr } : null;
  replays.set(result, { key, replay });
  return replay;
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
  const replay = cachedReplay(symbol, result, bars, tickRule);
  if (!replay) return missing('日 K 資料不足');
  const { price: stop, reason, since, brokenOn } = replay.stop;
  return { ok: true, stop, reason, atr: replay.atr, close, day, since, brokenOn,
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
  const state: SwingState = levels.brokenOn ? 'broken'
    : distancePct.lte(SWING_NEAR.pct) || gap.lte(new Money(levels.atr).times(SWING_NEAR.atr)) ? 'near'
      : new Money(levels.stop).gte(holding.averageCost) ? 'locked' : 'normal';
  const short = (day: string) => day.slice(5).replace('-', '/');
  const unconfirmed = quoted !== null && quoteDay! > levels.day;
  const notes: string[] = [];
  if (levels.brokenOn) notes.push(`${short(levels.brokenOn)} 收盤跌破停損價${gap.gte(0) ? '，現價已站回，收盤還沒確認' : levels.brokenOn < levels.day ? '，之後還沒站回' : ''}`);
  else {
    if (levels.since < levels.day) notes.push(`${short(levels.since)} 起的停損價，只上移不下移`);
    if (gap.lte(0)) notes.push(unconfirmed ? '現價已到停損價，收盤還沒確認' : '現價已到停損價');
  }
  if (levels.behind) notes.push(`日 K 只到 ${short(levels.day)}，之後的收盤還沒納入`);
  return {
    ok: true, state, price: price.toString(), priceDay: quoted === null ? levels.day : null, stop: levels.stop, reason: levels.reason,
    distancePct: distancePct.toString(), profit: result.profit, profitPct: result.percent,
    notes,
  };
}

const ORDER: Record<SwingState, number> = { broken: 0, near: 1, locked: 2, normal: 2 };
/** Broken, near, then the rest by distance; rows without a result go last. */
export function sortSwing<T extends { check: SwingCheck | null }>(rows: readonly T[]): T[] {
  const rank = ({ check }: T) => check?.ok ? ORDER[check.state] : 3;
  return [...rows].sort((a, b) => rank(a) - rank(b)
    || (a.check?.ok && b.check?.ok ? new Money(a.check.distancePct).cmp(b.check.distancePct) : 0));
}
