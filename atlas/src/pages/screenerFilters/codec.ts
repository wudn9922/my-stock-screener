import { CHART_PATTERNS, PATTERN_STAGES } from '../../report/chartPatterns';
import type { ForeignBuying } from '../../report/foreignRanking';
import type { InsiderCondition } from '../../report/insiderBuys';
import { FILTER_PARAM_MAX } from './pattern';
import {
  EMPTY_FILTERS, MAX_GATE_QUARTERS, MAX_GATE_YEARS, MAX_STREAK_YEARS, SHARE_DEFAULT, TREND_FLAGS,
  VOLATILITY_FILTERS, formatNumber, hasEpsCondition, needsGrowth, needsMonthlyRevenue, volatilityFilterByKey,
  type ExtraGrowthGate, type FilterRange, type FilterState, type GrowthGate, type YearGate,
} from './state';

const FOREIGN_CODES = [[1.5, '13'], [3, '13:3'], ['8w', '8']] as const satisfies readonly (readonly [ForeignBuying, string])[];
const INSIDER_CODES = [['cluster', '1'], ['buy', '2'], ['small', '3']] as const satisfies readonly (readonly [InsiderCondition, string])[];

/**
 * Screener filter conditions: state, the compact `f` URL encoding and the pure filter itself.
 *
 * Encoding (`;`-separated, canonical order, open range ends left empty, `~` also accepted):
 * `ema20:-5:5;tr:a20,a50,stack;hi:10;rs:80;rs3:0;rs1:0;vr:1.2;atr:3;rng:15;eps:8:15:75;epsy:2:15;epss:3;rev:4:10;revy:3:0;acc:1;tn:0;nd:keep`
 * - ema20: inclusive distance range in % (smallest fixed SMA when configured, otherwise EMA20)
 * - tr: trend flags (above MA20/50/200, MA20 rising, bullish stack 0 < d20 < d50 < d200, no downtrend, `near20` =
 *   close within −2%…+1% of the 20-day SMA, bounds included; the MA distance ranges stay retired)
 * - hi: within N% of the 52-week high; rs: RS percentile ≥ N (rank within the market's universe);
 *   rs3 / rs1: 3-month / 1-month relative return vs the market's benchmark index > N%
 * - vr: volume vs the previous session ≥ N (today ÷ yesterday)
 * - dayvol: minimum shares in the latest completed daily bar on the observation date.
 * - vol: 20-session average volume ≥ N (canonical integer shares; Taiwan input/display uses lots)
 * - amt:N: mean of close × volume over 20 complete sessions ≥ N (integer local currency; input in millions).
 * - cap:N: company value ≥ N (integer local currency).
 * - fb:13 (at least 1.5 points) or fb:13:3: foreign buying over 13 weeks; fb:8: a steady rise over 8 weeks. Taiwan only.
 * - fq:partial excludes limited; fq:good keeps good and unknown; fqeps:1 excludes recent four low-confidence EPS slots.
 *   Unknown financial quality is kept; unavailable group-wide data leaves the condition unapplied.
 * - atr:N: ATR% ≤ N (Wilder ATR14 ÷ close × 100, inclusive); rng:N: 20-day range width ≤ N% ((20-bar highest high −
 *   lowest low) ÷ lowest low × 100, inclusive). N is a positive number; stocks without the value are excluded, and a
 *   file without the column leaves the condition unapplied (「未套用」).
 * - pe: inclusive nonnegative P/E bounds, `pe:10:20`, `pe::20` or `pe:10:`. TTM first, annual fallback,
 *   matching the displayed figure; losses and missing figures are always excluded.
 * - per: inclusive percentile bounds (0–100) of the current P/E on the stock's own P/E river, `per::30` (cheapest
 *   30% of its own history), `per:70:` or `per:30:70`. Stocks without a river or a current P/E are always excluded.
 * - eps / rev: `N:X[:P]` quarterly YoY gate, epsy / revy: `N:X[:P]` annual one. Over the latest N periods (quarters
 *   1–12, years 1–10) a period is growth when its YoY ≥ X% (a turnaround counts, see tn), otherwise a decline; the
 *   stock passes when growth ÷ periods with data ≥ P% (the share, 1–100, default 100 = every period). Missing
 *   periods are left out of that count. Fewer than ceil(N/2) periods with data is 「資料不足」: kept only with nd:keep.
 *   The old `N:X` and `X` shapes mean P = 100. See `growthGatePasses`.
 * - epss:N: EPS grew for at least N fiscal years in a row, counting back from the latest one (see `epsStreak`)
 * - mrev:N:X / mrev3:X: Taiwan monthly revenue YoY; missing-period policy matches eps/rev.
 * - Repeated eps / epsy / rev / revy tokens add independent conditions, all combined with AND.
 * - acc:1 / accy:1: quarterly / annual EPS growth accelerates (the latest YoY is above the previous one).
 * - tn:0: loss-to-profit turnarounds do NOT count as growth: in an EPS gate they count as a decline, in the streak and
 *   acceleration they are missing (the default counts them as growth, in any period of the window)
 * - nd:keep keeps stocks whose fundamentals are missing (the default excludes them)
 * - kp:<all | patterns joined by ,>[:near | :broken]: K 線型態 of the last close (any listed pattern, in that stage)
 * Unknown or malformed tokens are ignored, so old or hand-edited links never break the page. That includes the
 * retired `ma20` / `ma50` / `ma200` ranges: they are dropped, not migrated. An old `vr:N` keeps its number
 * but now means today ÷ yesterday. Serialization keeps whole tokens within FILTER_PARAM_MAX (a token that would
 * not fit is dropped, never cut in half).
 */
export { FILTER_PARAM_MAX, FILTER_PARAM_PATTERN } from './pattern';

const number = (text: string | undefined): number | null => {
  if (text === undefined) return null;
  const trimmed = text.trim();
  if (!trimmed || trimmed === '~') return null;
  const value = Number(trimmed);
  return Number.isFinite(value) ? value : null;
};
const rangeOf = (min: number | null, max: number | null): FilterRange | null => {
  if (min === null && max === null) return null;
  return min !== null && max !== null && min > max ? { min: max, max: min } : { min, max };
};
/** Blank bounds are unrestricted; invalid, negative or reversed bounds cannot be applied. */
export function peRangeOf(lower: string, upper: string): FilterRange | null | undefined {
  const parse = (text: string): number | null | undefined => {
    if (!text.trim()) return null;
    if (!/^\d+(?:\.\d{1,2})?$/.test(text.trim())) return undefined;
    const value = Number(text);
    return Number.isFinite(value) && Number.isSafeInteger(Math.round(value * 100)) ? value : undefined;
  };
  const min = parse(lower), max = parse(upper);
  if (min === undefined || max === undefined || (min !== null && max !== null && min > max)) return undefined;
  return min === null && max === null ? null : { min, max };
}
/** P/E river percentile bounds: blank = open end, 0–100 with at most one decimal; invalid or reversed bounds cannot be applied. */
export function peRiverRangeOf(lower: string, upper: string): FilterRange | null | undefined {
  const parse = (text: string): number | null | undefined => {
    if (!text.trim()) return null;
    if (!/^\d{1,3}(?:\.\d)?$/.test(text.trim())) return undefined;
    const value = Number(text);
    return value >= 0 && value <= 100 ? value : undefined;
  };
  const min = parse(lower), max = parse(upper);
  if (min === undefined || max === undefined || (min !== null && max !== null && min > max)) return undefined;
  if ((min === null || min === 0) && (max === null || max === 100)) return null;
  return { min: min === 0 ? null : min, max: max === 100 ? null : max };
}
/** Quick choices of the filter sheet, matching the river's P10 / P30 / P70 / P90 lines. */
export const PE_RIVER_PRESETS: readonly { label: string; range: FilterRange }[] = [
  { label: '低於 P10', range: { min: null, max: 10 } },
  { label: '低於 P30', range: { min: null, max: 30 } },
  { label: 'P30–P70', range: { min: 30, max: 70 } },
  { label: '高於 P70', range: { min: 70, max: null } },
  { label: '高於 P90', range: { min: 90, max: null } },
];
/**
 * `N:X:P`, `N:X` (P = 100) or just `X` (1 period, P = 100) → periods within 1..maxPeriods, threshold X and share P
 * (1–100). Anything else (a wrong count of numbers, a share outside 1–100) is dropped.
 */
const gateOf = (parts: string[], maxPeriods: number): { periods: number; min: number; share: number } | null => {
  if (parts.length > 3) return null;
  const single = parts.length === 1;
  const periods = single ? 1 : number(parts[0]);
  const min = number(single ? parts[0] : parts[1]);
  const share = parts.length === 3 ? number(parts[2]) : SHARE_DEFAULT;
  if (periods === null || min === null || share === null) return null;
  if (!Number.isInteger(periods) || periods < 1 || periods > maxPeriods) return null;
  if (!(share > 0 && share <= SHARE_DEFAULT)) return null;
  return { periods, min, share };
};
const quarterGate = (parts: string[]): GrowthGate | null => {
  const gate = gateOf(parts, MAX_GATE_QUARTERS);
  return gate && { quarters: gate.periods, min: gate.min, share: gate.share };
};
const yearGate = (parts: string[]): YearGate | null => {
  const gate = gateOf(parts, MAX_GATE_YEARS);
  return gate && { years: gate.periods, min: gate.min, share: gate.share };
};
/** `epss:N` → the streak length 1–10 (exactly one number), or null. */
const streakOf = (parts: string[]): number | null => {
  const years = parts.length === 1 ? number(parts[0]) : null;
  return years !== null && Number.isInteger(years) && years >= 1 && years <= MAX_STREAK_YEARS ? years : null;
};

/** Parses an `f` parameter (or stored filters). Never throws; anything unusable is dropped. */
export function parseFilters(value: string | null | undefined): FilterState {
  const state: FilterState = { ...EMPTY_FILTERS, tr: [] };
  if (!value || value.length > FILTER_PARAM_MAX * 2) return state;
  for (const token of value.split(';')) {
    const [rawKey, ...parts] = token.split(':');
    const key = rawKey?.trim().toLowerCase();
    if (!key) continue;
    if (key === 'nonophigh' && parts.length === 1 && parts[0] === '1') { state.excludeHighNonOp = true; continue; }
    if (key === 'ib') {
      state.insider = parts.length === 1 ? INSIDER_CODES.find(([, code]) => code === parts[0])?.[0] ?? null : null;
      continue;
    }
    if (key === 'fb') {
      state.fbuy = FOREIGN_CODES.find(([, code]) => code === parts.join(':'))?.[0] ?? false;
      continue;
    }
    if (key === 'kp' && parts.length <= 2) {
      const names = new Set((parts[0] ?? '').split(','));
      const kinds = CHART_PATTERNS.filter(kind => names.has(kind));
      const stage = PATTERN_STAGES.find(value => value === parts[1]) ?? null;
      if (kinds.length || names.has('all')) state.kp = { kinds, stage };
      continue;
    }
    const volatility = volatilityFilterByKey.get(key);
    if (volatility) {
      const bound = parts.length === 1 ? number(parts[0]) : null;
      if (bound !== null && bound > 0) state[volatility.key] = bound;
      continue;
    }
    if (key === 'ema20') state.ema20 = rangeOf(number(parts[0]), number(parts[1]));
    else if (key === 'tr') {
      const flags = new Set((parts[0] ?? '').split(',').map((flag) => flag.trim().toLowerCase()));
      state.tr = TREND_FLAGS.filter((flag) => flags.has(flag));
    } else if (key === 'hi') {
      const hi = number(parts[0]);
      state.hi = hi !== null && hi > 0 && hi <= 100 ? hi : null;
    } else if (key === 'rs') {
      const rs = number(parts[0]);
      state.rs = rs !== null && rs >= 1 && rs <= 99 ? rs : null;
    } else if (key === 'rs3') state.rs3 = number(parts[0]);
    else if (key === 'rs1') state.rs1 = number(parts[0]);
    else if (key === 'vr') {
      const vr = number(parts[0]);
      state.vr = vr !== null && vr > 0 ? vr : null;
    } else if (key === 'vol') {
      const vol = parts.length === 1 ? number(parts[0]) : null;
      state.vol = vol !== null && Number.isSafeInteger(vol) && vol > 0 ? vol : null;
    } else if (key === 'dayvol') {
      const amount = parts.length === 1 ? number(parts[0]) : null;
      if (amount !== null && Number.isSafeInteger(amount) && amount > 0) state.dayVol = amount;
    } else if (key === 'amt') {
      const amt = parts.length === 1 ? number(parts[0]) : null;
      if (amt !== null && Number.isSafeInteger(amt) && amt > 0) state.amt = amt;
    } else if (key === 'cap') {
      const cap = parts.length === 1 ? number(parts[0]) : null;
      if (cap !== null && Number.isSafeInteger(cap) && cap > 0) state.cap = cap;
    } else if (key === 'fq' && parts.length === 1) {
      if (parts[0] === 'partial' || parts[0] === 'good') state.fq = parts[0];
    } else if (key === 'fqeps' && parts.length === 1 && parts[0] === '1') state.fqeps = true;
    else if (key === 'pe' && parts.length === 2) {
      const range = peRangeOf(parts[0]!, parts[1]!);
      if (range) state.pe = range;
    } else if (key === 'per' && parts.length === 2) {
      const range = peRiverRangeOf(parts[0]!, parts[1]!);
      if (range) state.per = range;
    } else if (key === 'mrev' && parts.length === 2) {
      const months = number(parts[0]), min = number(parts[1]);
      if (months !== null && Number.isInteger(months) && months >= 1 && months <= 12 && min !== null) state.mrev = { months, min };
    } else if (key === 'mrev3' && parts.length === 1) {
      const min = number(parts[0]);
      if (min !== null) state.mrev3 = min;
    } else if (key === 'eps' || key === 'rev' || key === 'epsy' || key === 'revy') {
      const kind = key === 'epsy' ? 'epsY' : key === 'revy' ? 'revY' : key;
      const gate = kind === 'epsY' || kind === 'revY' ? yearGate(parts) : quarterGate(parts);
      if (gate) {
        if (!state[kind]) Object.assign(state, { [kind]: gate });
        else state.extraGates = [...(state.extraGates ?? []), { kind, gate } as ExtraGrowthGate];
      }
    } else if (key === 'epss') state.epss = streakOf(parts);
    else if (key === 'acc') state.accel = parts[0]?.trim() !== '0';
    else if (key === 'accy') state.accelY = parts[0]?.trim() !== '0';
    else if (key === 'tn') state.turn = parts[0]?.trim() !== '0';
    else if (key === 'nd') state.keepMissing = parts[0]?.trim().toLowerCase() === 'keep';
  }
  return state;
}

const formatRangeParam = (range: FilterRange) =>
  `${range.min === null ? '' : formatNumber(range.min)}:${range.max === null ? '' : formatNumber(range.max)}`;
/** `eps:N:X`, with `:P` only when the share is not the default (so the old links are canonical). */
const gateParam = (name: string, periods: number, min: number, share: number) =>
  `${name}:${periods}:${formatNumber(min)}${share === SHARE_DEFAULT ? '' : `:${formatNumber(share)}`}`;

/** Canonical `f` text; '' when nothing is set. Whole tokens only: one that would not fit is dropped. */
export function serializeFilters(state: FilterState): string {
  const tokens: string[] = [];
  if (state.kp) {
    const { kinds, stage } = state.kp;
    tokens.push(`kp:${CHART_PATTERNS.filter(kind => kinds.includes(kind)).join(',') || 'all'}${stage ? `:${stage}` : ''}`);
  }
  if (state.ema20) tokens.push(`ema20:${formatRangeParam(state.ema20)}`);
  const flags = TREND_FLAGS.filter((flag) => state.tr.includes(flag));
  if (flags.length) tokens.push(`tr:${flags.join(',')}`);
  if (state.hi !== null) tokens.push(`hi:${formatNumber(state.hi)}`);
  if (state.rs !== null) tokens.push(`rs:${formatNumber(state.rs)}`);
  if (state.rs3 !== null) tokens.push(`rs3:${formatNumber(state.rs3)}`);
  if (state.rs1 !== null) tokens.push(`rs1:${formatNumber(state.rs1)}`);
  if (state.vr !== null) tokens.push(`vr:${formatNumber(state.vr)}`);
  if (state.vol !== null) tokens.push(`vol:${state.vol}`);
  if (state.dayVol != null) tokens.push(`dayvol:${state.dayVol}`);
  if (state.amt != null) tokens.push(`amt:${state.amt}`);
  if (state.cap != null) tokens.push(`cap:${state.cap}`);
  if (state.insider) tokens.push(`ib:${INSIDER_CODES.find(([condition]) => condition === state.insider)![1]}`);
  if (state.fbuy) tokens.push(`fb:${FOREIGN_CODES.find(([rule]) => rule === state.fbuy)![1]}`);
  if (state.fq) tokens.push(`fq:${state.fq}`);
  if (state.fqeps) tokens.push('fqeps:1');
  for (const { key } of VOLATILITY_FILTERS) {
    const bound = state[key];
    // Preserve the actual bound in URLs/saved filters; a display-rounded value may be zero.
    if (bound != null) tokens.push(`${key}:${String(bound).replace('e+', 'e')}`);
  }
  if (state.excludeHighNonOp) tokens.push('nonophigh:1');
  if (state.pe) tokens.push(`pe:${formatRangeParam(state.pe)}`);
  if (state.per) tokens.push(`per:${formatRangeParam(state.per)}`);
  if (state.eps) tokens.push(gateParam('eps', state.eps.quarters, state.eps.min, state.eps.share));
  if (state.epsY) tokens.push(gateParam('epsy', state.epsY.years, state.epsY.min, state.epsY.share));
  if (state.epss !== null) tokens.push(`epss:${state.epss}`);
  if (state.rev) tokens.push(gateParam('rev', state.rev.quarters, state.rev.min, state.rev.share));
  if (state.mrev) tokens.push(`mrev:${state.mrev.months}:${formatNumber(state.mrev.min)}`);
  if (state.mrev3 != null) tokens.push(`mrev3:${formatNumber(state.mrev3)}`);
  if (state.revY) tokens.push(gateParam('revy', state.revY.years, state.revY.min, state.revY.share));
  for (const { kind, gate } of state.extraGates ?? [])
    tokens.push(gateParam(kind.toLowerCase(), 'years' in gate ? gate.years : gate.quarters, gate.min, gate.share));
  if (state.accel) tokens.push('acc:1');
  if (state.accelY) tokens.push('accy:1');
  // `tn` only matters with an EPS condition, `nd` with any fundamental one.
  if (!state.turn && hasEpsCondition(state)) tokens.push('tn:0');
  if (state.keepMissing && (needsGrowth(state) || needsMonthlyRevenue(state))) tokens.push('nd:keep');
  let text = '';
  for (const token of tokens) {
    const next = text ? `${text};${token}` : token;
    if (next.length <= FILTER_PARAM_MAX) text = next;
  }
  return text;
}
