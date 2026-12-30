import { Money, decimalText } from '../holdings/model';

export const strategyLabels = {
  ma: '均線進場', boxBottom: '箱型底部', priorLow: '前低進場', boxBreak: '突破箱型', highBreak: '突破前高', manual: '手動停損',
} as const;
export type Strategy = keyof typeof strategyLabels;
/** Long buys first; short (contracts only) sells first, so every level and stop sits on the other side of the entry. */
export type Side = 'long' | 'short';
export const shortStrategyLabels: Record<Strategy, string> = {
  ma: '均線進場', boxBottom: '箱型頂部', priorLow: '前高進場', boxBreak: '跌破箱型', highBreak: '跌破前低', manual: '手動停損',
};
export type Market = 'TW' | 'US' | 'MEXC';
export type Price = string | number | null;
export type TickRule = 'tw-stock' | 'unverified';
export const defaultPolicy = (market: Market) => ({
  riskPct: '1', distancePct: '6', buyPct: { TW: '0.3', US: '0.1', MEXC: '0.05' }[market],
  sellPct: { TW: '0.3', US: '0.1', MEXC: '0.05' }[market], shockPct: market === 'TW' ? '10' : '30',
});

export function number(value: Price) {
  if (value === null || (typeof value === 'string' && !/^\d+(?:\.\d+)?$/.test(value.trim()))) return null;
  try { const n = new Money(value); return n.isFinite() && n.gte(0) ? n : null; } catch { return null; }
}
export function positive(value: Price) { const d = number(value); return d?.gt(0) ? d : null; }
export function percent(value: Price, inclusive = false) {
  const n = number(value);
  return n && (inclusive ? n.lte(100) : n.lt(100)) ? n.div(100) : null;
}
// TWSE Operating Rules art. 62 / TPEx mainboard trading system; only an explicit
// catalog stock classification may select this table. Never infer a US tick or apply stock ticks to funds.
export function stopAtTick(raw: InstanceType<typeof Money>, rule: TickRule) {
  if (rule === 'unverified') return raw;
  const tick = raw.lt(10) ? '.01' : raw.lt(50) ? '.05' : raw.lt(100) ? '.1' : raw.lt(500) ? '.5' : raw.lt(1000) ? '1' : '5';
  return raw.div(tick).floor().times(tick);
}
export interface StopInput { strategy: Strategy; entry: Price; ma: Price; key: Price; manual: Price; distancePct: Price; tickRule: TickRule; side?: Side }
export type StopResult = { ok: false; reason: string } | { ok: true; price: string; raw: string; source: 'ma' | 'key' | 'manual' };
export function resolveEntryStop(input: StopInput): StopResult {
  const entry = positive(input.entry), short = input.side === 'short';
  /** Distance from the entry to a price on the losing side; negative on the winning side. */
  const risk = (price: InstanceType<typeof Money>) => short ? price.minus(entry!) : entry!.minus(price);
  if (!entry) return { ok: false, reason: '請輸入有效的預計進場價。' };
  const threshold = percent(input.distancePct, true);
  const baseline = positive(input.ma);
  if (input.strategy === 'ma' && baseline && risk(baseline).lt(0)) {
    return { ok: false, reason: short ? '目前價格在均線之上，放空的均線進場不適用，可改用前高或手動停損。'
      : '目前價格在均線之下，均線進場不適用，可改用前低或手動停損。' };
  }
  const buffer = short ? '1.015' : '0.985';
  const ma = baseline?.times(buffer);
  const breakout = input.strategy === 'boxBreak' || input.strategy === 'highBreak';
  if (breakout && !threshold) return { ok: false, reason: '請輸入 0～100% 的均線距離門檻。' };
  // The 6% test uses the actual, rounded stop: never select an MA that exceeds the threshold when traded.
  const effectiveMa = ma && stopAtTick(ma, input.tickRule);
  const useMa = input.strategy === 'ma' || (breakout && effectiveMa && effectiveMa.gt(0) && risk(effectiveMa).gt(0)
    && risk(effectiveMa).lte(entry.times(threshold!)));
  const source = useMa ? 'ma' : input.strategy === 'manual' ? 'manual' : 'key';
  const raw = source === 'ma' ? ma : source === 'manual' ? positive(input.manual)
    : positive(input.key)?.times(breakout ? buffer : 1);
  if (!raw) return { ok: false, reason: source === 'ma' ? '缺少有效的前一交易日均線，請提供數值。' : source === 'key' ? '缺少策略關鍵價，請選擇圖上價位或手動指定。' : '請輸入有效的手動停損價。' };
  const price = stopAtTick(raw, input.tickRule);
  if (price.lte(0) || risk(raw).lte(0) || risk(price).lte(0))
    return { ok: false, reason: short ? '放空的停損價必須高於預計進場價。' : '停損價必須大於零且低於預計進場價。' };
  return { ok: true, price: price.toString(), raw: raw.toString(), source };
}

export interface SizingInput {
  capital: Price; entry: Price; stop: Price; risk: { kind: 'percent' | 'amount'; value: Price };
  /** Smallest tradable amount: 1 share, 1,000 for a Taiwan lot, or a coin fraction / the coins in one contract. */
  lot: Price; buyPct: Price; sellPct: Price; shockPct: Price;
  side?: Side;
  /** Contracts put in 1/leverage of the position; stocks and spot coins pay all of it. */
  leverage?: Price;
}
function sizingBasis(input: SizingInput) {
  const A = positive(input.capital), P = positive(input.entry), S = positive(input.stop), short = input.side === 'short';
  const r = input.risk.kind === 'percent' ? percent(input.risk.value, true) : positive(input.risk.value);
  const fb = percent(input.buyPct), fs = percent(input.sellPct), shock = percent(input.shockPct, true);
  const lot = positive(input.lot), L = positive(input.leverage ?? 1);
  if (!A || !P || !S || (short ? S.lte(P) : S.gte(P)) || !r?.gt(0) || !fb || !fs || !shock || !lot || !L || L.lt(1)) return null;
  const R = input.risk.kind === 'percent' ? A.times(r) : r;
  /** Loss per unit when it is closed at `price`, opening and closing costs included. */
  const lossAt = (price: typeof P) => (short ? price.minus(P) : P.minus(price)).plus(P.times(fb)).plus(price.times(fs));
  const D = lossAt(S), stressed = lossAt(P.times(short ? shock.plus(1) : new Money(1).minus(shock)));
  return { A, P, R, D, L, lot, buy: P.div(L).plus(P.times(fb)), stressed, Q: R.dividedToIntegerBy(D.times(lot)).times(lot) };
}
/** Money outcome of holding exactly Q units, both fees included. */
function outcome({ A, P, R, D, L, buy, stressed }: NonNullable<ReturnType<typeof sizingBasis>>, Q: InstanceType<typeof Money>) {
  const invested = Q.times(buy), loss = Q.times(D), stressLoss = Q.times(stressed), notional = Q.times(P);
  return {
    shares: decimalText(Q), riskBudget: R.toString(), perShareRisk: D.toString(), invested: invested.toString(),
    stopLoss: loss.toString(), stopPct: loss.div(A).times(100).toString(), exceedsCapital: invested.gt(A),
    stressLoss: stressLoss.toString(), stressPct: stressLoss.div(A).times(100).toString(),
    /** Position size at the entry price, and the part of it the account puts in. */
    notional: notional.toString(), margin: notional.div(L).toString(),
  };
}
export function sizeEntry(input: SizingInput) {
  const basis = sizingBasis(input);
  return basis && outcome(basis, basis.Q);
}

export interface PlanInput extends Omit<SizingInput, 'lot'> {
  /** Account cash, or null when unknown (total capital is then the limit). Negative cash buys nothing. */
  cash: string | null;
  /** Taiwan: whole lots of 1,000 when at least one fits, otherwise odd-lot shares. */
  preferLots: boolean;
  /** Coins only: the smallest tradable amount. Stocks are whole shares. */
  step?: string;
}
/** The size to show: the risk formula, then capped by what the money can actually buy. */
export function planEntry({ cash, preferLots, step = '1', ...input }: PlanInput) {
  const basis = sizingBasis({ ...input, lot: step });
  if (!basis) return null;
  const lots = (Q: typeof basis.Q) => Q.dividedToIntegerBy(1000).times(1000);
  const available = cash === null ? basis.A : Money.max(0, Money.min(basis.A, cash));
  const affordable = Money.min(basis.Q, available.dividedToIntegerBy(basis.buy.times(basis.lot)).times(basis.lot));
  const inLots = preferLots && affordable.gte(1000);
  const shares = inLots ? lots(affordable) : affordable;
  const wanted = preferLots && basis.Q.gte(1000) ? lots(basis.Q) : basis.Q;
  const oneLot = outcome(basis, new Money(1000));
  return {
    ...outcome(basis, shares),
    unit: inLots ? 'lot' as const : preferLots ? 'odd' as const : 'share' as const,
    investedPct: shares.times(basis.buy).div(basis.A).times(100).toString(),
    /** Set only when money, not risk, decided the size. */
    cappedBy: shares.lt(wanted) ? cash === null ? 'capital' as const : 'cash' as const : null,
    riskShares: decimalText(wanted),
    /** Why a Taiwan plan shows odd lots: what a single whole lot would lose at the stop. */
    oneLot: preferLots && !inLots ? { loss: oneLot.stopLoss, pct: oneLot.stopPct } : null,
  };
}
export type EntryPlan = NonNullable<ReturnType<typeof planEntry>>;

/** Coins have no whole-share rule: keep steps worth roughly 0.01–0.1 USDT, and whole coins below 0.1 USDT. */
export function coinStep(price: Price) {
  const P = positive(price);
  if (!P) return '1';
  const digits = Math.min(8, Math.max(0, Math.floor(Math.log10(P.toNumber())) + 2));
  return new Money(10).pow(-digits).toFixed();
}

export interface HeldPosition { side: Side; quantity: string; averagePrice: string }
/** The whole position after buying `added` more: its new average, and what closing all of it at the stop would bring. */
export function addToPosition(held: HeldPosition, plan: Pick<EntryPlan, 'shares' | 'stopLoss'> | null, entry: Price, stop: Price, sellPct: Price) {
  const Q = positive(held.quantity), cost = positive(held.averagePrice), P = positive(entry), S = positive(stop), fs = percent(sellPct);
  if (!Q || !cost || !P || !S || !fs) return null;
  const added = new Money(plan?.shares ?? 0), quantity = Q.plus(added);
  const heldResult = Q.times(held.side === 'short' ? cost.minus(S) : S.minus(cost)).minus(Q.times(S).times(fs));
  return {
    added: decimalText(added), quantity: decimalText(quantity),
    average: Q.times(cost).plus(added.times(P)).div(quantity).toString(),
    /** Signed: positive when the stop still leaves the whole position in profit. */
    atStop: heldResult.minus(plan?.stopLoss ?? 0).toString(),
  };
}

/** An isolated contract is closed by the exchange once the loss nears its margin, about 1/leverage from the entry. */
export function stopBeyondLiquidation(distancePct: Price, leverage: Price) {
  const away = positive(distancePct), L = positive(leverage);
  return !!away && !!L && L.gt(1) && away.gte(new Money(90).div(L));
}

/** Price gaining twice the entry-to-stop distance. A reference, not a forecast. */
export function twoRPrice(entry: Price, stop: Price, tickRule: TickRule, side: Side = 'long') {
  const P = positive(entry), S = positive(stop);
  if (!P || !S || (side === 'short' ? S.lte(P) : S.gte(P))) return null;
  const target = stopAtTick(P.plus(P.minus(S).times(2)), tickRule);
  return target.gt(0) ? target.toString() : null;
}
