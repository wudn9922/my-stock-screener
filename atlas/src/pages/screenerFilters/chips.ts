import { CHART_PATTERN_LABELS, PATTERN_STAGE_LABELS, type PatternFilter } from '../../report/chartPatterns';
import { foreignBuyingLabel } from '../../report/foreignRanking';
import { INSIDER_CONDITION_LABELS } from '../../report/insiderBuys';
import { formatMarketVolume, formatMarketVolumeDetail } from '../../ui/format';
import { trendFlagUnavailable } from './availability';
import {
  SHARE_DEFAULT, TREND_FLAGS, TREND_LABELS, VOLATILITY_FILTERS, formatAmount, formatCap, formatNumber, hasEpsCondition,
  volatilityFilterByKey, type FilterAvailability, type FilterKey, type FilterRange, type FilterState, type GrowthGate,
  type TrendFlag, type YearGate,
} from './state';

export type ChipId = Exclude<FilterKey, 'tr'> | `tr:${TrendFlag}` | `growth:${number}` | 'turn' | 'excludeHighNonOp';
export interface FilterChip {
  id: ChipId;
  key: FilterKey;
  label: string;
  /** Exact threshold when the display rounds fractional lots. */
  detail?: string;
  /** Why the condition is not applied to the current rows; null when it is. */
  unavailable: string | null;
}

const signed = (value: number) => `${value > 0 ? '+' : ''}${formatNumber(value)}`;
export function formatRange(range: FilterRange, unit = '%'): string {
  if (range.min !== null && range.max !== null) return `${signed(range.min)}～${signed(range.max)}${unit}`;
  if (range.min !== null) return `≥${signed(range.min)}${unit}`;
  return `≤${signed(range.max ?? 0)}${unit}`;
}
/** 「≤P30」「≥P70」「P30～P70」. */
export function formatPeRiverRange(range: FilterRange): string {
  if (range.min !== null && range.max !== null) return `P${formatNumber(range.min)}～P${formatNumber(range.max)}`;
  return range.min !== null ? `≥P${formatNumber(range.min)}` : `≤P${formatNumber(range.max ?? 100)}`;
}
export function formatPeRange(range: FilterRange): string {
  if (range.min !== null && range.max !== null) return `${formatNumber(range.min)}～${formatNumber(range.max)} 倍`;
  return range.min !== null ? `≥${formatNumber(range.min)} 倍` : `≤${formatNumber(range.max ?? 0)} 倍`;
}
/** Chip text of a growth gate: `EPS YoY 近8季皆≥15%`, or with a share `EPS YoY 近8季成長≥75%（≥15%）`. */
const gateChipText = (head: string, unit: '季' | '年', periods: number, min: number, share: number): string => {
  const threshold = formatNumber(min);
  if (periods === 1) return `${head} ≥${threshold}%`;
  if (share >= SHARE_DEFAULT) return `${head} 近${periods}${unit}皆≥${threshold}%`;
  return `${head} 近${periods}${unit}成長≥${formatNumber(share)}%（≥${threshold}%）`;
};
export function gateLabel(name: string, gate: GrowthGate): string {
  return gateChipText(`${name} YoY`, '季', gate.quarters, gate.min, gate.share);
}
export function yearGateLabel(name: string, gate: YearGate): string {
  return gateChipText(`${name} 年增`, '年', gate.years, gate.min, gate.share);
}

/**
 * The condition in words, for the filter sheet: 「近 8 季中至少 75% 的季度 EPS 年增 ≥ 15%」, 「近 8 季的 EPS 年增皆 ≥ 15%」
 * (P = 100) or 「最近 1 季的 EPS 年增 ≥ 15%」. `subject` is e.g. 「EPS 年增」.
 */
export function gateSentence(subject: string, unit: '季' | '年', periods: number, min: number, share: number): string {
  const threshold = `${formatNumber(min)}%`;
  if (periods === 1) return `最近 1 ${unit}的 ${subject} ≥ ${threshold}`;
  if (share >= SHARE_DEFAULT) return `近 ${periods} ${unit}的 ${subject}皆 ≥ ${threshold}`;
  return `近 ${periods} ${unit}中至少 ${formatNumber(share)}% 的${unit === '季' ? '季度' : '年度'} ${subject} ≥ ${threshold}`;
}
/**
 * The pass count in words: 「成長 6 次／衰退 2 次」 = with all N periods present, at least ceil(N × P) growth periods
 * and at most the rest declining. With the periods missing the same ratio applies to those with data.
 */
export function gateCountText(periods: number, share: number): string {
  const growth = Math.ceil((periods * share) / SHARE_DEFAULT - 1e-9);
  return `成長 ${growth} 次／衰退 ${periods - growth} 次`;
}
export const streakLabel = (years: number): string => `EPS 連續成長 ≥${years} 年`;

/** 「型態 箱型、W底／ABC・快突破」. */
export const patternLabel = ({ kinds, stage }: PatternFilter): string =>
  `型態 ${kinds.length ? kinds.map(kind => CHART_PATTERN_LABELS[kind]).join('、') : '全部'}${stage ? `・${PATTERN_STAGE_LABELS[stage]}` : ''}`;

/** One removable chip per condition (each trend flag separately), in the encoding's order. */
export function activeChips(state: FilterState, availability?: FilterAvailability, market: 'TW' | 'US' = 'US', hasFixedMAs = false): FilterChip[] {
  const chips: Omit<FilterChip, 'unavailable'>[] = [];
  if (state.kp) chips.push({ id: 'kp', key: 'kp', label: patternLabel(state.kp) });
  if (state.ema20) chips.push({ id: 'ema20', key: 'ema20', label: `${hasFixedMAs ? '固定最小均線／EMA20' : 'EMA20'} 乖離 ${formatRange(state.ema20)}` });
  for (const flag of TREND_FLAGS)
    if (state.tr.includes(flag)) chips.push({ id: `tr:${flag}`, key: 'tr', label: TREND_LABELS[flag] });
  if (state.hi !== null) chips.push({ id: 'hi', key: 'hi', label: `距52週高 ≤${formatNumber(state.hi)}%` });
  if (state.rs !== null) chips.push({ id: 'rs', key: 'rs', label: `RS 百分位 ≥${formatNumber(state.rs)}` });
  if (state.rs3 !== null)
    chips.push({ id: 'rs3', key: 'rs3', label: state.rs3 === 0 ? '3月強於大盤' : `3月相對強弱 >${signed(state.rs3)}%` });
  if (state.rs1 !== null)
    chips.push({ id: 'rs1', key: 'rs1', label: state.rs1 === 0 ? '1月強於大盤' : `1月相對強弱 >${signed(state.rs1)}%` });
  if (state.vr !== null) chips.push({ id: 'vr', key: 'vr', label: `量比 ≥${formatNumber(state.vr)}` });
  if (state.vol !== null) chips.push({
    id: 'vol', key: 'vol', label: `20 日均量 ≥${formatMarketVolume(state.vol, market)}`,
    ...(market === 'TW' && state.vol >= 1000 && state.vol % 1000 !== 0
      ? { detail: `實際門檻：${formatMarketVolumeDetail(state.vol, market)}` } : {}),
  });
  if (state.dayVol != null) chips.push({ id: 'dayVol', key: 'dayVol', label: `最新日 K 成交量 ≥${formatMarketVolume(state.dayVol, market)}` });
  if (state.amt != null) chips.push({ id: 'amt', key: 'amt', label: `20 日均額 ≥${formatAmount(state.amt, market)}` });
  if (state.cap != null) chips.push({ id: 'cap', key: 'cap', label: `市值 ≥${formatCap(state.cap, market)}` });
  if (state.insider) chips.push({ id: 'insider', key: 'insider', label: INSIDER_CONDITION_LABELS[state.insider] });
  if (state.fbuy) chips.push({ id: 'fbuy', key: 'fbuy', label: foreignBuyingLabel(state.fbuy) });
  if (state.fq) chips.push({ id: 'fq', key: 'fq', label: state.fq === 'good' ? '財報品質：良好或未知' : '財報品質：排除有限' });
  if (state.fqeps) chips.push({ id: 'fqeps', key: 'fqeps', label: '排除近4季低信心 EPS' });
  for (const { key, title, chipSuffix } of VOLATILITY_FILTERS) {
    const bound = state[key];
    if (bound != null) chips.push({ id: key, key, label: `${title} ≤${formatNumber(bound)}${chipSuffix}` });
  }
  if (state.excludeHighNonOp) chips.push({ id: 'excludeHighNonOp', key: 'pe', label: '排除業外占比高的' });
  if (state.pe) chips.push({ id: 'pe', key: 'pe', label: `本益比 ${formatPeRange(state.pe)}` });
  if (state.per) chips.push({ id: 'per', key: 'per', label: `河流分位 ${formatPeRiverRange(state.per)}` });
  if (state.eps) chips.push({ id: 'eps', key: 'eps', label: gateLabel('EPS', state.eps) });
  if (state.epsY) chips.push({ id: 'epsY', key: 'epsY', label: yearGateLabel('EPS', state.epsY) });
  if (state.epss !== null) chips.push({ id: 'epss', key: 'epss', label: streakLabel(state.epss) });
  if (state.rev) chips.push({ id: 'rev', key: 'rev', label: gateLabel('營收', state.rev) });
  if (state.mrev) chips.push({ id: 'mrev', key: 'mrev', label: `近 ${state.mrev.months} 月營收年增 ≥${formatNumber(state.mrev.min)}%` });
  if (state.mrev3 != null) chips.push({ id: 'mrev3', key: 'mrev3', label: `近 3 月累計營收年增 ≥${formatNumber(state.mrev3)}%` });
  if (state.revY) chips.push({ id: 'revY', key: 'revY', label: yearGateLabel('營收', state.revY) });
  (state.extraGates ?? []).forEach(({ kind, gate }, index) => {
    const name = kind.startsWith('eps') ? 'EPS' : '營收';
    chips.push({ id: `growth:${index}`, key: kind, label: 'years' in gate ? yearGateLabel(name, gate) : gateLabel(name, gate) });
  });
  if (state.accel) chips.push({ id: 'accel', key: 'accel', label: '季度 EPS 成長加速' });
  if (state.accelY) chips.push({ id: 'accelY', key: 'accelY', label: '年度 EPS 成長加速' });
  if (!state.turn && hasEpsCondition(state)) chips.push({ id: 'turn', key: 'eps', label: '不含虧轉盈' });
  return chips.map((chip) => ({
    ...chip,
    unavailable: !availability
      ? null
      : chip.id.startsWith('tr:')
        ? trendFlagUnavailable(chip.id.slice(3) as TrendFlag, availability)
        : availability[chip.key],
  }));
}

export function countFilters(state: FilterState): number {
  return activeChips(state).length;
}

/** The state without one chip's condition. */
export function removeFilter(state: FilterState, id: ChipId): FilterState {
  const next: FilterState = { ...state, tr: [...state.tr] };
  const volatility = volatilityFilterByKey.get(id);
  if (volatility) next[volatility.key] = null;
  else if (id.startsWith('tr:')) next.tr = next.tr.filter((flag) => `tr:${flag}` !== id);
  else if (id.startsWith('growth:')) next.extraGates = (state.extraGates ?? []).filter((_, index) => `growth:${index}` !== id);
  else if (id === 'eps' || id === 'rev' || id === 'epsY' || id === 'revY') {
    const index = next.extraGates?.findIndex(({ kind }) => kind === id) ?? -1;
    if (index >= 0) {
      Object.assign(next, { [id]: next.extraGates![index].gate });
      next.extraGates = next.extraGates!.filter((_, i) => i !== index);
    } else next[id] = null;
  } else if (id === 'chg' || id === 'ema20' || id === 'epss' || id === 'pe' || id === 'per') next[id] = null;
  else if (id === 'hi' || id === 'rs' || id === 'rs3' || id === 'rs1' || id === 'vr' || id === 'vol') next[id] = null;
  else if (id === 'amt' || id === 'cap' || id === 'dayVol' || id === 'fq' || id === 'kp') next[id] = null;
  else if (id === 'insider') next.insider = null;
  else if (id === 'excludeHighNonOp' || id === 'fqeps' || id === 'fbuy') next[id] = false;
  else if (id === 'mrev' || id === 'mrev3') next[id] = null;
  else if (id === 'accel') next.accel = false;
  else if (id === 'accelY') next.accelY = false;
  else if (id === 'turn') next.turn = true;
  return next;
}
