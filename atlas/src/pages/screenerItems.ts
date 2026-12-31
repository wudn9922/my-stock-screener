import { patternDetail, patternText, type PatternRow } from '../report/chartPatterns';
import { ITEM_STATUSES, itemStatusOf, type GroupItem, type ItemStatus } from '../report/schema';
import type { GrowthFile, GrowthOrigin, GrowthRecord } from '../fundamentals/GrowthProvider';
import { formatPercent, toneClass } from '../ui/format';
import { MONTH_RETURN, MONTH_RETURN_PERIOD } from './screenerLabels';
import { presentQuarterlyEps } from './screenerEps';
import { LEVEL_TEXT } from '../ui/financials/qualityLabels';
import { epsStreak, gateTally, growthRecordFor, maDeviation, screenerMa, type FixedScreenerMas, type FilterState, type GrowthGate, type YearGate } from './screenerFilters';

export type SortMode = 'default' | 'gain' | 'loss' | 'symbol' | 'ma' | 'rs' | 'hi' | 'vr' | 'ma50' | 'r21' | 'eps';
export const SORT_LABELS: Record<SortMode, string> = {
  default: '報告順序',
  gain: '漲幅高→低',
  loss: '跌幅高→低',
  symbol: '代號',
  ma: 'EMA20 乖離（大→小）',
  rs: 'RS 百分位（強→弱）',
  hi: '距52週高（近→遠）',
  vr: '量比（今日÷昨日，大→小）',
  ma50: 'MA50 乖離（大→小）',
  r21: `${MONTH_RETURN}（高→低）`,
  eps: 'EPS YoY（高→低）',
};
/** Sorts that need the screener metrics (`metrics`) or, for `eps`, the US growth file. */
export const METRIC_SORTS: readonly SortMode[] = ['ma', 'rs', 'hi', 'vr', 'ma50', 'r21'];

export interface SortContext {
  growth?: GrowthFile | null;
  asOf?: string | null;
  fixedMAs?: FixedScreenerMas;
  dailyLatent?: boolean;
}

/** Latest-quarter EPS YoY (a loss-to-profit turn sorts above every finite value). */
function epsYoY(item: GroupItem, growth: GrowthFile | null | undefined): number | null {
  const record = growthRecordFor(item, growth);
  if (!record || presentQuarterlyEps(record).exceptional) return null;
  return record.epsYoY[0] ?? (record.epsTurn ? Number.MAX_VALUE : null);
}

/** Filters (ticker / name / note) and sorts a group's rows. Pure; exported for tests. */
export function filterAndSortItems(
  items: readonly GroupItem[],
  query: string,
  sort: SortMode,
  context: SortContext = {},
): GroupItem[] {
  const q = query.trim().toLowerCase();
  const filtered = q
    ? items.filter(
        (item) =>
          item.symbol.toLowerCase().includes(q) ||
          item.name.toLowerCase().includes(q) ||
          (item.note ?? '').toLowerCase().includes(q),
      )
    : [...items];
  const byNumber = (value: (item: GroupItem) => number | null | undefined, direction: 1 | -1) => (a: GroupItem, b: GroupItem) => {
    const x = value(a) ?? null,
      y = value(b) ?? null;
    if (x === null && y === null) return 0;
    if (x === null) return 1;
    if (y === null) return -1;
    return direction * (x - y);
  };
  if (sort === 'gain') filtered.sort(byNumber((item) => item.changePct, -1));
  else if (sort === 'loss') filtered.sort(byNumber((item) => item.changePct, 1));
  else if (sort === 'ma') filtered.sort(byNumber((item) => item.metrics?.ema20, -1));
  else if (sort === 'symbol') filtered.sort((a, b) => a.symbol.localeCompare(b.symbol));
  else if (sort === 'rs') {
    const rank = byNumber((item) => item.metrics?.rsRank, -1),
      rs63 = byNumber((item) => item.metrics?.rs63, -1);
    const volume = byNumber((item) => item.volume, -1);
    filtered.sort((a, b) => rank(a, b) || (context.dailyLatent ? volume(a, b) : rs63(a, b)));
  } else if (sort === 'hi') filtered.sort(byNumber((item) => item.metrics?.fromHi52, -1));
  else if (sort === 'vr') filtered.sort(byNumber((item) => item.metrics?.volVsPrev, -1));
  else if (sort === 'ma50') filtered.sort(byNumber((item) => maDeviation(item, 50), -1));
  else if (sort === 'r21') filtered.sort(byNumber((item) => item.metrics?.r21, -1));
  else if (sort === 'eps') filtered.sort(byNumber((item) => epsYoY(item, context.growth), -1));
  // Stable date grouping keeps numeric comparisons within one observation date.
  // The market's modal date comes first; other dates are explicitly labelled in UI.
  if (context.asOf && !['default', 'symbol', 'eps'].includes(sort)) {
    filtered.sort((a, b) => {
      if (a.asOf === b.asOf) return 0;
      if (a.asOf === context.asOf) return -1;
      if (b.asOf === context.asOf) return 1;
      return (b.asOf ?? '').localeCompare(a.asOf ?? '');
    });
  }
  // Failed rows have no prices or metrics: they always close the list, whatever the sort.
  return filtered.some((item) => item.status === 'failed')
    ? [...filtered.filter((item) => item.status !== 'failed'), ...filtered.filter((item) => item.status === 'failed')]
    : filtered;
}

// ---------------------------------------------------------------- report status view

export type StatusView = 'all' | ItemStatus;
export const STATUS_VIEWS: readonly StatusView[] = ['all', ...ITEM_STATUSES];
export const STATUS_VIEW_LABELS: Record<StatusView, string> = {
  all: '全部', matched: '符合', unmatched: '未符合', failed: '資料無法判定',
};

export function statusCounts(items: readonly GroupItem[]): Record<ItemStatus, number> {
  const counts = { matched: 0, unmatched: 0, failed: 0 };
  for (const item of items) counts[itemStatusOf(item)] += 1;
  return counts;
}

/** The rows of a group for the chosen view; the report's order (matched, unmatched, failed) is kept. */
export function itemsForView(items: readonly GroupItem[], view: StatusView): readonly GroupItem[] {
  if (view === 'all') return items;
  return items.filter((item) => itemStatusOf(item) === view);
}

export function resultCountText(shown: readonly GroupItem[], total: number, view: StatusView, showStatusViews: boolean): string {
  if (view === 'all' && showStatusViews) {
    const counts = statusCounts(shown);
    return ITEM_STATUSES.map(status => `${STATUS_VIEW_LABELS[status]} ${counts[status]} 檔`).join(' · ');
  }
  return shown.length === total ? `${shown.length} 檔` : `${shown.length} / ${total} 檔`;
}

// ---------------------------------------------------------------- row pills

export type MetricPill = 'kp' | 'fbuy' | 'rs' | 'hi' | 'vr' | 'ma50' | 'ema20' | 'r21' | 'eps' | 'rev' | 'epsY' | 'revY' | 'epss';
const MAX_PILLS = 2;
/** Fundamental pills (EPS / revenue growth) have their own allowance so a growth filter always shows its numbers. */
const MAX_GROWTH_PILLS = 5;
const GROWTH_PILLS: readonly MetricPill[] = ['eps', 'rev', 'epsY', 'revY', 'epss'];
export const isGrowthPill = (key: MetricPill): boolean => GROWTH_PILLS.includes(key);

/**
 * Extra row pills: the sort's metric first, then the filtered ones (at most two technical ones plus the
 * growth ones of the active growth filters; MA pills follow).
 */
export function rowMetricPills(sort: SortMode, state: FilterState, maList: readonly number[]): MetricPill[] {
  const keys: MetricPill[] = [];
  const add = (key: MetricPill) => {
    if (!keys.includes(key) && !(key === 'ma50' && maList.slice(0, 3).includes(50))) keys.push(key);
  };
  if (state.kp) add('kp');
  if (state.fbuy) add('fbuy');
  if (sort === 'ma') add('ema20');
  if (sort === 'rs' || sort === 'hi' || sort === 'vr' || sort === 'ma50' || sort === 'r21' || sort === 'eps') add(sort);
  if (state.ema20) add('ema20');
  if (state.rs !== null || state.rs3 !== null || state.rs1 !== null) add('rs');
  if (state.hi !== null) add('hi');
  if (state.vr !== null) add('vr');
  if (state.eps || state.accel) add('eps');
  if (state.epsY || state.accelY) add('epsY');
  if (state.rev) add('rev');
  if (state.revY) add('revY');
  for (const entry of state.extraGates ?? []) add(entry.kind);
  if (state.epss !== null) add('epss');
  const technical = keys.filter((key) => !isGrowthPill(key)).slice(0, MAX_PILLS);
  const growth = keys.filter(isGrowthPill).slice(0, MAX_GROWTH_PILLS);
  return keys.filter((key) => technical.includes(key) || growth.includes(key));
}

export interface PillContent {
  text: string;
  title: string;
  tone: 'up' | 'down' | 'flat';
  growth?: { marks: string[]; details: string[] };
}

/** The first matching chart pattern; the title lists all of them. */
export function patternPill(rows: readonly PatternRow[]): PillContent | null {
  if (!rows.length) return null;
  return {
    text: `${patternText(rows[0]!)}${rows.length > 1 ? ` ＋${rows.length - 1}` : ''}`,
    title: rows.map(patternDetail).join('；'),
    tone: rows[0]!.status === 'broken' ? 'up' : 'flat',
  };
}

/** The growth gate a metric pill counts its periods against (the applied condition of that metric), or null. */
export function gateForPill(state: FilterState, key: MetricPill): GrowthGate | YearGate | (GrowthGate | YearGate)[] | null {
  if (key !== 'eps' && key !== 'rev' && key !== 'epsY' && key !== 'revY') return null;
  const gates = [state[key], ...(state.extraGates ?? []).filter(({ kind }) => kind === key).map(({ gate }) => gate)]
    .filter((gate): gate is GrowthGate | YearGate => gate !== null);
  return gates.length > 1 ? gates : gates[0] ?? null;
}

/**
 * Text of one metric pill for a row; null when the row has no value for it. With an applied growth `gate` the pill
 * also shows the row's 成長 / 衰退 count over the gate's periods (missing ones are not counted).
 */
export function metricPill(
  item: GroupItem,
  key: MetricPill,
  growth?: GrowthFile | null,
  includeTurn = true,
  gate: GrowthGate | YearGate | (GrowthGate | YearGate)[] | null = null,
  fixedMAs?: FixedScreenerMas,
): PillContent | null {
  const m = item.metrics;
  switch (key) {
    case 'kp': // Not report metrics: see patternPill and foreignSteadyPill.
    case 'fbuy':
      return null;
    case 'rs': {
      if (m?.rsRank == null && m?.rs63 == null) return null;
      const bench = m.rsBench === '^TWII' ? '加權指數' : (m.rsBench ?? '大盤');
      return {
        text: m.rsRank !== null ? `RS ${m.rsRank}` : `RS3M ${formatPercent(m.rs63, 0)}`,
        title: `RS 百分位 ${m.rsRank ?? '—'}（1–99；3／6／9／12 個月相對報酬加權 40/20/20/20 的市場排名）· 相對${bench}：1個月 ${formatPercent(m.rs21, 1)}、3個月 ${formatPercent(m.rs63, 1)}`,
        tone: m.rs63 === null ? 'flat' : toneClass(m.rs63),
      };
    }
    case 'hi': {
      if (m?.fromHi52 == null) return null;
      const window = m.hiBars && m.hiBars < 240 ? `近${m.hiBars}日高點` : '52週高點';
      return { text: `距高 ${formatPercent(m.fromHi52, 1)}`, title: `收盤距${window} ${formatPercent(m.fromHi52, 2)}`, tone: 'flat' };
    }
    case 'vr':
      if (m?.volVsPrev == null) return null;
      return {
        text: `量比 ${m.volVsPrev.toFixed(m.volVsPrev >= 10 ? 0 : 1)}`,
        title: `今日成交量 ÷ 前一交易日成交量 = ${m.volVsPrev.toFixed(2)}`,
        tone: 'flat',
      };
    case 'ema20': {
      const reference = fixedMAs ? screenerMa(item, fixedMAs) : { distance: m?.ema20 ?? null, label: 'EMA20' };
      if (reference.distance === null) return null;
      return { text: `${reference.label} ${formatPercent(reference.distance, 1)}`, title: `收盤相對 ${reference.label} 的乖離`, tone: toneClass(reference.distance, 1) };
    }
    case 'ma50': {
      const distance = maDeviation(item, 50);
      if (distance === null) return null;
      return { text: `MA50 ${formatPercent(distance, 1)}`, title: '收盤相對 MA50 的乖離', tone: toneClass(distance, 1) };
    }
    case 'r21':
      if (m?.r21 == null) return null;
      return { text: `${MONTH_RETURN} ${formatPercent(m.r21, 1)}`, title: MONTH_RETURN_PERIOD, tone: toneClass(m.r21) };
    case 'eps':
    case 'rev':
    case 'epsY':
    case 'revY': {
      const record = growthRecordFor(item, growth);
      if (!record) return null;
      const annual = key === 'epsY' || key === 'revY';
      const isEps = key === 'eps' || key === 'epsY';
      const values = annual ? (isEps ? record.epsYoYAnnual : record.revYoYAnnual) : isEps ? record.epsYoY : record.revYoY;
      const turns = isEps ? (annual ? record.epsTurnAnnual : record.epsTurnQ) : [];
      const latest = values[0] ?? null;
      const compactEps = key === 'eps' ? presentQuarterlyEps(record) : null;
      const name = { eps: 'EPS', rev: '營收', epsY: 'EPS年', revY: '營收年' }[key];
      const excluded = isEps ? record.excludedEpsQ : 0;
      const { details, derived } = growthDetail(record, isEps, excluded);
      const gates = Array.isArray(gate) ? gate : gate ? [gate] : [];
      const tallies = gates.map((entry) => gateDetail(entry, values, turns, includeTurn, annual ? 0 : excluded));
      const tally = tallies[0] ?? null;
      const tallyText = tally ? ` 成${tally.growth}／衰${tally.decline}` : '';
      const isTurn = latest === null && turns[0];
      if (latest === null && !isTurn && (annual || !(excluded & 1))) return null;
      if (isTurn) details.unshift(`${annual ? '最新一年' : '最新一季'}由虧轉盈（去年同期為虧損，YoY 無法計算）。`);
      if (compactEps?.exceptional) details.unshift(compactEps.detail);
      details.push(...tallies.map((entry) => entry.text));
      return {
        text: `${name} ${compactEps?.exceptional ? compactEps.label : isTurn ? '轉盈' : formatPercent(latest, 0)}${tallyText}`,
        title: details.join('；'),
        tone: isTurn ? 'up' : toneClass(latest),
        growth: { details, marks: growthMarks(record, !annual && derived, !annual && excluded !== 0) },
      };
    }
    case 'epss': {
      const record = growthRecordFor(item, growth);
      if (!record) return null;
      const streak = epsStreak(record, includeTurn);
      if (streak.years < 1) return null;
      // Ten is the stored horizon: a streak that reaches it may be longer.
      const count = `${streak.years}${streak.stop === null ? '+' : ''}`;
      const { details } = growthDetail(record, true, record.excludedEpsQ);
      details.unshift(`年度 EPS 連續成長 ${count} 年（從最新年度往回數，年增率 > 0${includeTurn ? '，含虧轉盈' : ''}）。`);
      return {
        text: `EPS連增 ${count}年`,
        title: details.join('；'),
        tone: 'up',
        growth: { details, marks: growthMarks(record, false, false) },
      };
    }
  }
}

/** Label the missing slots for display, leaving the filter's tally and denominator intact. */
function gateDetail(
  gate: GrowthGate | YearGate,
  values: readonly (number | null)[],
  turns: readonly boolean[],
  includeTurn: boolean,
  excluded: number,
) {
  const periods = 'years' in gate ? gate.years : gate.quarters;
  const tally = gateTally(values, periods, gate.min, turns, includeTurn);
  const unit = 'years' in gate ? '年' : '季';
  let low = 0;
  for (let slot = 0; slot < periods; slot++) {
    if ((excluded & (1 << slot)) && values[slot] == null && !turns[slot]) low += 1;
  }
  const missing = tally.missing - low;
  const omitted = [low ? `低信心排除 ${low} 季` : '', missing ? `缺資料 ${missing} ${unit}` : ''].filter(Boolean);
  const omissionText = omitted.length ? `、${omitted.join('、')}（不計入）` : '';
  const text = `近${periods}${unit}：成長 ${tally.growth} ${unit}、衰退 ${tally.decline} ${unit}${omissionText}（YoY ≥ ${Number(gate.min.toFixed(2))}% 算成長）`;
  return { ...tally, text };
}

function growthMarks(record: GrowthRecord, derived: boolean, excluded: boolean): string[] {
  const quality = record.quality && record.quality !== 'good' ? LEVEL_TEXT[record.quality] : '';
  return [derived ? '推' : '', excluded ? '低' : '', quality].filter(Boolean);
}

/** Plain names of the growth sources (growth.json `src` / `srcY`, the us-growth file). */
export const GROWTH_ORIGIN_LABELS: Record<GrowthOrigin, string> = {
  sec: 'SEC 財報（companyfacts）',
  yahoo: 'Yahoo 財報',
  mops: '公開資訊觀測站（官方財報）',
  finmind: 'FinMind（源自公開資訊觀測站）',
  frames: 'SEC XBRL frames',
  'us-growth': 'Yahoo Finance 季資料',
};
const originText = (origin: GrowthOrigin | null) => (origin ? GROWTH_ORIGIN_LABELS[origin] : '—');
/**
 * `+30% / +20% / —`: newest first; a dash is a period without a number, 轉盈 a loss-to-profit turn. The periods
 * older than the last one with a number or a turn are left out (the masks always span the whole horizon).
 */
const historyText = (values: readonly (number | null)[], turns: readonly boolean[], excluded = 0) => {
  let count = Math.max(values.length, turns.length);
  while (count > 0 && values[count - 1] == null && !turns[count - 1]) count -= 1;
  if (excluded) count = Math.max(count, 32 - Math.clz32(excluded));
  return count
    ? Array.from({ length: count }, (_, slot) => (values[slot] != null ? formatPercent(values[slot]!, 0) : turns[slot] ? '轉盈' : excluded & (1 << slot) ? '低' : '—')).join(' / ')
    : '—';
};

/**
 * Details with both quarterly and annual YoY (newest → older), the latest period ends, the source of each
 * block and whether a quarterly slot compares a derived Q4 (full year − first three quarters).
 */
function growthDetail(record: GrowthRecord, eps: boolean, excluded: number) {
  const quarterlyValues = eps ? record.epsYoY : record.revYoY;
  const quarterly = historyText(quarterlyValues, eps ? record.epsTurnQ : [], excluded);
  const annual = historyText(eps ? record.epsYoYAnnual : record.revYoYAnnual, eps ? record.epsTurnAnnual : []);
  const origin = eps ? record.originQ.eps : record.originQ.rev;
  // derivedQ describes growth.json's quarters; the Yahoo quarterly file has no derived Q4 flags
  const derived =
    origin !== 'us-growth' &&
    record.derivedQ.some((flag, slot) => flag && (quarterlyValues[slot] != null || (eps && record.epsTurnQ[slot])));
  const details = [
    `季度（最新→較舊）${quarterly}${record.latest ? `，最新季 ${record.latest}` : ''}${derived ? '（含以全年減前三季推算的第 4 季）' : ''}`,
    `年度（最新→較舊）${annual}${record.latestAnnual ? `，最新年度 ${record.latestAnnual}` : ''}`,
    `來源：季度 ${originText(origin)}、年度 ${originText(record.originY)}`,
  ];
  if (record.quality && record.quality !== 'good') details.push(`財報品質：${LEVEL_TEXT[record.quality]}`);
  if (excluded) details.push('「低」表示該季 EPS 年增因低信心資料被排除而缺值。');
  return { details, derived };
}

// ---------------------------------------------------------------- row note

/**
 * A daily-report note that only repeats the close and the MA distances a row already shows: `現價:<n>`, then
 * optional `距MA<n>:<±n>%` segments behind `|`. Numbers end at a fixed delimiter, so the match cannot backtrack badly.
 */
const REDUNDANT_ROW_NOTE = /^現價[:：][+-]?\d[\d,]*(?:\.\d+)?(?:\s*\|\s*距MA\d+[:：][+-]?\d[\d,]*(?:\.\d+)?%)*$/;

/** True when the row can leave its note out because the note only repeats numbers the row shows. Search still reads it. */
export function isRedundantRowNote(note: string | undefined | null): boolean {
  return REDUNDANT_ROW_NOTE.test(note?.trim() ?? '');
}
