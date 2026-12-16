import { Money } from '../holdings/model';

export const strategyLabels = {
  ma: '均線進場', boxBottom: '箱型底部', priorLow: '前低進場', boxBreak: '突破箱型', highBreak: '突破前高', manual: '手動停損',
} as const;
export type Strategy = keyof typeof strategyLabels;
export type Market = 'TW' | 'US';
export type Price = string | number | null;
export type TickRule = 'tw-stock' | 'unverified';
export const defaultPolicy = (market: Market) => ({
  riskPct: '1', distancePct: '6', buyPct: market === 'TW' ? '0.3' : '0.1',
  sellPct: market === 'TW' ? '0.3' : '0.1', shockPct: market === 'TW' ? '10' : '30',
});

function number(value: Price) {
  if (value === null || (typeof value === 'string' && !/^\d+(?:\.\d+)?$/.test(value.trim()))) return null;
  try { const n = new Money(value); return n.isFinite() && n.gte(0) ? n : null; } catch { return null; }
}
function positive(value: Price) { const d = number(value); return d?.gt(0) ? d : null; }
function percent(value: Price, inclusive = false) {
  const n = number(value);
  return n && (inclusive ? n.lte(100) : n.lt(100)) ? n.div(100) : null;
}
// TWSE Operating Rules art. 62 / TPEx mainboard trading system; only an explicit
// catalog stock classification may select this table. Never infer a US tick or apply stock ticks to funds.
function stopAtTick(raw: InstanceType<typeof Money>, rule: TickRule) {
  if (rule === 'unverified') return raw;
  const tick = raw.lt(10) ? '.01' : raw.lt(50) ? '.05' : raw.lt(100) ? '.1' : raw.lt(500) ? '.5' : raw.lt(1000) ? '1' : '5';
  return raw.div(tick).floor().times(tick);
}
export interface StopInput { strategy: Strategy; entry: Price; ma: Price; key: Price; manual: Price; distancePct: Price; tickRule: TickRule }
export type StopResult = { ok: false; reason: string } | { ok: true; price: string; raw: string; source: 'ma' | 'key' | 'manual' };
export function resolveEntryStop(input: StopInput): StopResult {
  const entry = positive(input.entry);
  if (!entry) return { ok: false, reason: '請輸入有效的預計進場價。' };
  const threshold = percent(input.distancePct, true);
  const baseline = positive(input.ma);
  if (input.strategy === 'ma' && baseline?.gt(entry)) {
    return { ok: false, reason: '目前價格在均線之下，均線進場不適用，可改用前低或手動停損。' };
  }
  const ma = baseline?.times('0.985');
  const breakout = input.strategy === 'boxBreak' || input.strategy === 'highBreak';
  if (breakout && !threshold) return { ok: false, reason: '請輸入 0～100% 的均線距離門檻。' };
  // The 6% test uses the actual, rounded stop: never select an MA that exceeds the threshold when traded.
  const effectiveMa = ma && stopAtTick(ma, input.tickRule);
  const useMa = input.strategy === 'ma' || (breakout && effectiveMa && effectiveMa.gt(0) && effectiveMa.lt(entry)
    && entry.minus(effectiveMa).lte(entry.times(threshold!)));
  const source = useMa ? 'ma' : input.strategy === 'manual' ? 'manual' : 'key';
  const raw = source === 'ma' ? ma : source === 'manual' ? positive(input.manual)
    : positive(input.key)?.times(breakout ? '0.985' : 1);
  if (!raw) return { ok: false, reason: source === 'ma' ? '缺少有效的前一交易日均線，請提供數值。' : source === 'key' ? '缺少策略關鍵價，請選擇圖上價位或手動指定。' : '請輸入有效的手動停損價。' };
  const price = stopAtTick(raw, input.tickRule);
  if (price.lte(0) || raw.gte(entry) || price.gte(entry)) return { ok: false, reason: '停損價必須大於零且低於預計進場價。' };
  return { ok: true, price: price.toString(), raw: raw.toString(), source };
}

export interface SizingInput {
  capital: Price; entry: Price; stop: Price; risk: { kind: 'percent' | 'amount'; value: Price };
  lot: 1 | 1000; buyPct: Price; sellPct: Price; shockPct: Price;
}
export function sizeEntry(input: SizingInput) {
  const A = positive(input.capital), P = positive(input.entry), S = positive(input.stop);
  const r = input.risk.kind === 'percent' ? percent(input.risk.value, true) : positive(input.risk.value);
  const fb = percent(input.buyPct), fs = percent(input.sellPct), shock = percent(input.shockPct, true);
  if (!A || !P || !S || S.gte(P) || !r?.gt(0) || !fb || !fs || !shock || ![1, 1000].includes(input.lot)) return null;
  const R = input.risk.kind === 'percent' ? A.times(r) : r;
  const buy = P.times(fb.plus(1)), proceeds = S.times(new Money(1).minus(fs)), D = buy.minus(proceeds);
  const Q = R.dividedToIntegerBy(D.times(input.lot)).times(input.lot);
  const invested = Q.times(buy), loss = Q.times(D);
  const stressedProceeds = P.times(new Money(1).minus(shock)).times(new Money(1).minus(fs));
  const stressLoss = Q.times(buy.minus(stressedProceeds));
  return {
    shares: Q.toFixed(0), riskBudget: R.toString(), perShareRisk: D.toString(), invested: invested.toString(),
    stopLoss: loss.toString(), stopPct: loss.div(A).times(100).toString(), exceedsCapital: invested.gt(A),
    stressLoss: stressLoss.toString(), stressPct: stressLoss.div(A).times(100).toString(),
  };
}

/** Odd-lot alternative tries the same risk calculation; as an actionable alternative,
 * it also limits quantity to what the supplied capital could actually buy. */
export function boardLotShortfall(input: SizingInput, result: NonNullable<ReturnType<typeof sizeEntry>>, buyingCash: Price = input.capital) {
  if (input.lot !== 1000 || result.shares !== '0') return null;
  const capital = positive(input.capital), entry = positive(input.entry), buyFee = percent(input.buyPct);
  const cash = number(buyingCash) ?? new Money(0);
  const odd = sizeEntry({ ...input, lot: 1 });
  if (!capital || !entry || !buyFee || !odd) return null;
  const perShareCost = entry.times(buyFee.plus(1));
  const shares = Money.min(odd.shares, cash.dividedToIntegerBy(perShareCost));
  const minimumLoss = new Money(result.perShareRisk).times(input.lot);
  return {
    shares: shares.toFixed(0), minimumLoss: minimumLoss.toString(),
    minimumPct: minimumLoss.div(capital).times(100).toString(),
  };
}
