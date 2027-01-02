import { decisionDividendSteps, scaleDividendBar } from '../chart/dividendView';
import { confirmedCash, usesUsDecisionDividends, type DividendReceipt } from '../market-data/usDecisionDividends';
import { defaultMovingAverage } from '../app/defaultMovingAverage';
import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { autoStop, stopLevels } from '../risk/autoStop';
import { stopAtTick, type TickRule } from '../risk/entrySizing';
import { cashAt, priceFactor, type CashTimeline } from './swingCashEvidence';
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
  /** Legacy unadjusted stop for comparison, not a book cost or an execution. */
  originalStop?: string;
  decisionCash?: CashTimeline;
};

const missing = (reason: string) => ({ ok: false, reason }) as const;

/** The stop suggested after the last of these completed bars, using its close as the entry. */
function stopAfter(symbol: string, bars: readonly Bar[], tickRule: TickRule) {
  const indicator = defaultMovingAverage(symbol, '1D'), value = lastMovingAverage(bars, indicator);
  const stop = autoStop(bars, { entry: bars.at(-1)?.close ?? null, tickRule, ma: value ? { value, label: `${indicator.type} ${indicator.period}` } : null });
  return stop.ok ? { price: stop.price, reason: stop.rule === 'atr' ? '收盤價減 2 倍 ATR（14 日平均波動）' : stop.reason } : null;
}

interface StopInForce { price: string; reason: string; since: string; brokenOn: string | null }
/** Return new decision-only bars; chart/portfolio history is neither mutated nor cached here. */
function analyticalBars(symbol: string, bars: readonly Bar[], view: CashTimeline, dates?: Map<number, string>): readonly Bar[] {
  if (!view.some(v => v.factor !== null && v.factor !== 1)) return bars;
  const profile = getMarketProfile(symbol);
  return bars.map(b => {
    let day = dates?.get(b.time);
    if (day === undefined) { day = calendarDate(b.time, profile); dates?.set(b.time, day); }
    const f = priceFactor(view, day);
    return scaleDividendBar(b, f);
  });
}
function rebased(held: StopInForce, view: CashTimeline, rule: TickRule): string {
  const f = priceFactor(view, held.since);
  return f === 1 ? held.price : stopAtTick(new Money(held.price).times(f), rule).toString();
}
/** The stop only moves up; a close below it freezes it until a later close is back at or above it. */
function replayStop(symbol: string, bars: readonly Bar[], tickRule: TickRule, cash?: CashTimeline): StopInForce | null {
  const profile = getMarketProfile(symbol);
  const dates = new Map<number, string>();
  let active = null as StopInForce | null;
  for (let end = Math.max(1, bars.length - SWING_SESSIONS + 1); end <= bars.length; end++) {
    const last = bars[end - 1]!, day = calendarDate(last.time, profile);
    const held: StopInForce | null = active;
    // Each ratchet and breach is evaluated at THAT close. In particular, do
    // not replay past stop decisions on a chart adjusted to today's numeraire.
    const view = cash?.length ? cashAt(cash, day, marketDateTime(day, profile.sessionCloseMinutes, profile) * 1000) : [];
    if (view.some(v => v.day === day && v.factor === null)) continue;
    const heldNow = held ? rebased(held, view, tickRule) : null;
    if (held && heldNow !== null && new Money(last.close).lt(heldNow)) {
      active = { ...held, brokenOn: held.brokenOn ?? day };
      continue;
    }
    const own = stopAfter(symbol, analyticalBars(symbol, bars.slice(0, end), view, dates), tickRule);
    if (own && (!held || held.brokenOn || new Money(own.price).gte(heldNow!))) active = { ...own, since: day, brokenOn: null };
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

const cashReplays = new WeakMap<BarResult, { key: string; evidence: CashTimeline | DividendReceipt; levels: SwingLevels }>();

/** Per symbol. Completed bars only, so a live quote never moves the stop. */
export function swingLevels(symbol: string, result: BarResult | null, completed: CompletedEntrySession | null, nowMs: number, tickRule: TickRule, cash?: CashTimeline, usReceipt?: DividendReceipt | null): SwingLevels {
  if (!result) return missing('日 K 讀取失敗，請稍後再打開');
  if (result.dataState === 'simulated') return missing('只有模擬日 K，不計算');
  if (result.priceBasis !== 'split-adjusted') return missing('日 K 未確認已還原分割，不計算');
  const history = completedDailyBars(symbol, result, completed, nowMs);
  if (!history) return missing('沒有可用的日 K');
  if (history.tooOld) return missing(`日 K 只到 ${history.day.replaceAll('-', '/')}，資料太舊`);
  const { bars, day } = history, close = bars.at(-1)!.close;
  const replay = cachedReplay(symbol, result, bars, tickRule);
  if (!replay) return missing('日 K 資料不足');
  // Baseline is retained for display. Never touch the original bars or the
  // account's average cost/current P&L; only the hypothetical stop is rebased.
  const profile = getMarketProfile(symbol), today = sessionDate(nowMs / 1000, profile);
  const first = calendarDate(bars[0]!.time, profile);
  const us = usesUsDecisionDividends(symbol);
  const actions = us ? confirmedCash(symbol, usReceipt, nowMs) : null;
  if (us && !actions) return missing('除息未確認，暫不判定停損');
  const usCash = actions && decisionDividendSteps(bars, actions, profile, today).map(({ date, factor }) =>
    ({ day: date, factor, at: marketDateTime(date, 0, profile) * 1000 }));
  if (usCash?.some(r => r.factor === null)) return missing('除息未確認，暫不判定停損');
  const evidence = us ? usReceipt : cash;
  const relevant = usCash ?? (profile.market === 'TW' && !symbol.startsWith('^') && cash?.filter(r => r.day > first));
  const view = relevant ? cashAt(relevant, today, nowMs) : [];
  if (view.some(r => r.day === today && r.factor === null))
    return missing('除息未確認，暫不判定停損');
  if (evidence && view.some(r => r.factor !== null && r.factor !== 1)) {
    const key = [symbol, tickRule, bars.length, day, today, completed?.day, ...view.map(r => r.day + ':' + r.at + ':' + r.factor)].join('|');
    const cached = cashReplays.get(result);
    if (cached?.evidence === evidence && cached.key === key) return cached.levels;
    const held = replayStop(symbol, bars, tickRule, relevant || undefined);
    if (!held) return missing('日 K 資料不足');
    const adjusted = analyticalBars(symbol, bars, view);
    const atr = stopLevels(adjusted, adjusted.at(-1)!.close).atr;
    if (atr === null) return missing('日 K 資料不足');
    const levels: SwingLevels = { ok: true, stop: rebased(held, view, tickRule), reason: held.reason,
      originalStop: replay.stop.price, decisionCash: view, atr, close, day,
      since: held.since, brokenOn: held.brokenOn, behind: !!completed && day < completed.day };
    cashReplays.set(result, { key, evidence, levels });
    return levels;
  }
  const { price: stop, reason, since, brokenOn } = replay.stop;
  return { ok: true, stop, reason, atr: replay.atr, close, day, since, brokenOn,
    behind: !!completed && day < completed.day };
}

export type SwingCheck = { ok: false; reason: string } | {
  ok: true; state: SwingState; price: string; /** Set when the price is the last completed close, not the page quote. */ priceDay: string | null;
  stop: string; reason: string; distancePct: string; profit: string | null; profitPct: string | null; originalStopForProfit?: string; notes: string[];
};

/** Per holding: where the price is against the stop, and the gross result of selling everything at it. */
export function swingCheck(holding: Holding, quote: HoldingQuote | undefined, levels: SwingLevels): SwingCheck {
  if (!levels.ok) return levels;
  const quoteDay = quote && (quote.asOf.length > 10 ? sessionDate(Date.parse(quote.asOf) / 1000, getMarketProfile(holding.symbol)) : quote.asOf);
  const quoted = quote && quoteDay! >= levels.day && new Money(quote.price).gt(0) ? quote.price : null;
  const price = new Money(quoted ?? levels.close);
  const comparative = levels.decisionCash
    ? price.times(priceFactor(levels.decisionCash, quoted !== null ? quoteDay! : levels.day)) : price;
  const gap = comparative.minus(levels.stop), distancePct = gap.div(comparative).times(100);
  // Changing a decision threshold is not a change to an account's P&L,
  // including the pre-existing hypothetical stop scenario shown in this card.
  const originalStopForProfit = levels.originalStop !== undefined && levels.originalStop !== levels.stop ? levels.originalStop : undefined;
  const result = valueHolding(holding, { price: originalStopForProfit ?? levels.stop, previous: null, asOf: levels.day, source: '' });
  const state: SwingState = levels.brokenOn ? 'broken'
    : distancePct.lte(SWING_NEAR.pct) || gap.lte(new Money(levels.atr).times(SWING_NEAR.atr)) ? 'near'
      : new Money(levels.stop).gte(holding.averageCost) ? 'locked' : 'normal';
  const short = (day: string) => day.slice(5).replace('-', '/');
  const unconfirmed = quoted !== null && quoteDay! > levels.day;
  const notes: string[] = [];
  if (levels.originalStop !== undefined && levels.originalStop !== levels.stop)
    notes.push(`已按現金除息調整；原停損價 ${levels.originalStop}`);
  if (levels.brokenOn) notes.push(`${short(levels.brokenOn)} 收盤跌破停損價${gap.gte(0) ? '，現價已站回，收盤還沒確認' : levels.brokenOn < levels.day ? '，之後還沒站回' : ''}`);
  else {
    if (levels.since < levels.day) notes.push(`${short(levels.since)} 起的停損價，只上移不下移`);
    if (gap.lte(0)) notes.push(unconfirmed ? '現價已到停損價，收盤還沒確認' : '現價已到停損價');
  }
  if (levels.behind) notes.push(`日 K 只到 ${short(levels.day)}，之後的收盤還沒納入`);
  return {
    ok: true, state, price: price.toString(), priceDay: quoted === null ? levels.day : null, stop: levels.stop, reason: levels.reason,
    distancePct: distancePct.toString(), profit: result.profit, profitPct: result.percent,
    ...(originalStopForProfit !== undefined ? { originalStopForProfit } : {}), notes,
  };
}

const ORDER: Record<SwingState, number> = { broken: 0, near: 1, locked: 2, normal: 2 };
/** Broken, near, then the rest by distance; rows without a result go last. */
export function sortSwing<T extends { check: SwingCheck | null }>(rows: readonly T[]): T[] {
  const rank = ({ check }: T) => check?.ok ? ORDER[check.state] : 3;
  return [...rows].sort((a, b) => rank(a) - rank(b)
    || (a.check?.ok && b.check?.ok ? new Money(a.check.distancePct).cmp(b.check.distancePct) : 0));
}
