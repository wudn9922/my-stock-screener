import {
  hasFinmindHistory,
  hasSecHistory,
  provenance,
  type FinancialHistory,
  type PeriodKind,
  type PeriodSource,
  type Revision,
} from '../../fundamentals/FinancialHistory';
import {
  FIELD_LABELS,
  METRICS,
  METRIC_GROUPS,
  contextOf,
  metricSeries,
  periodLabels,
  yearAgoIndex,
  windowAverage,
  windowCagr,
  yoy,
  type Basis,
  type CagrResult,
  type ChangeResult,
  type MetricId,
  type MetricResult,
  type MetricUnit,
  type PeriodLabel,
  comparableValues,
} from '../../fundamentals/financialMetrics';
import { restatedEpsLabel, type EpsDisplayBasis } from '../../fundamentals/epsBasis';
import type { StatementGaps } from '../../report/statementGaps';
import { toneClass } from '../format';

/**
 * View model and text for the financials page: which periods each chart shows, the headline value,
 * YoY / CAGR chips, number formatting in 億 / 兆, and the honest notes about depth and provenance.
 * Pure (no React), so it is unit-tested with the synthetic fixtures.
 */

/** Default bars per chart: annual 10 years, quarterly five years (the table shows every period). */
export const CHART_PERIODS: Record<PeriodKind, number> = { annual: 10, quarterly: 20 };
export type ChartSpan = number | 'all';
/** Range choices offered on the charts: years for annual, quarters for quarterly. */
export const SPAN_OPTIONS: Record<PeriodKind, readonly number[]> = { annual: [5, 10, 15], quarterly: [12, 20, 40, 60] };

export interface SpanOption {
  span: number;
  /** A range needs at least that many periods in the file. */
  enabled: boolean;
}
export function spanOptions(kind: PeriodKind, count: number): SpanOption[] {
  return SPAN_OPTIONS[kind].map((span) => ({ span, enabled: count >= span }));
}
export const spanLabel = (kind: PeriodKind, span: number) => (kind === 'annual' ? `${span}年` : `${span}季`);

/** Indices (ascending) of the last `span` periods of a block of `count`; every period when there are fewer. */
export function windowIndices(count: number, span: number): number[] {
  const shown = Math.max(0, Math.min(count, span));
  return Array.from({ length: shown }, (_, i) => count - shown + i);
}

export interface MetricView {
  id: MetricId;
  label: string;
  /** Chart title: the label, or 「還原 EPS（依配股追溯調整）」 when the EPS shown are restated. */
  title: string;
  unit: MetricUnit;
  results: MetricResult[];
  values: (number | null)[];
  /** YoY for every period (same alignment as the cards); index-aligned with `values`. */
  changes: ChangeResult[];
  /** Period indices drawn in the chart (ascending). */
  window: number[];
  /** Latest period with a value (null when none in the whole block). */
  latestIndex: number | null;
  yoy: ChangeResult | null;
  /** Money / EPS: CAGR over the chart window (quarterly: same fiscal quarter). */
  cagr: CagrResult | null;
  /** Percentages / multiples: mean over the chart window. */
  average: { value: number | null; count: number } | null;
  /** Currency of the formula's amounts where it differs from the page's (a ratio of a statement shown in dollars). */
  currency?: string;
}

export interface FinancialsView {
  kind: PeriodKind;
  /** EPS display basis the view was built with. */
  epsBasis: EpsDisplayBasis;
  labels: PeriodLabel[];
  latestSecQuarterSupplement?: boolean;
  /** Investment company (BDC): the two amounts below are its own lines, and nothing else applies. */
  bdc?: true;
  metrics: Record<MetricId, MetricView>;
}

/** The two BDC amounts take the places of 營收 and 淨利 on this page only; stored fields stay separate. */
export const BDC_METRIC_IDS: readonly MetricId[] = ['revenue', 'netIncome'];
const BDC_LINES: Partial<Record<MetricId, { label: string; field: 'investmentIncome' | 'operatingChange' }>> = {
  revenue: { label: '投資總收入', field: 'investmentIncome' },
  netIncome: { label: '營運淨資產增減', field: 'operatingChange' },
};

/**
 * `span` is the number of periods drawn (defaults to CHART_PERIODS); the full series stays in every value array.
 * `epsBasis`: EPS on today's share basis (還原, default) or as reported (公告); YoY and CAGR compare restated EPS either way.
 */
export function buildView(
  history: FinancialHistory,
  kind: PeriodKind,
  span: ChartSpan = CHART_PERIODS[kind],
  epsBasis: EpsDisplayBasis = 'restated',
): FinancialsView {
  const ctx = contextOf(history, kind, epsBasis);
  const labels = periodLabels(history, kind);
  const ends = ctx.series.end;
  const count = ends.length;
  const window = windowIndices(count, span === 'all' ? count : span);
  const quarters = labels.map((label) => label.fq);
  const metrics = {} as Record<MetricId, MetricView>;
  for (const group of METRIC_GROUPS)
    for (const id of group.metrics) {
      const bdcLine = ctx.series.bdcOperations ? BDC_LINES[id] : undefined;
      const def = bdcLine ? { ...METRICS[id], label: bdcLine.label } : METRICS[id];
      const results = bdcLine
        ? ends.map((_, i): MetricResult => {
            const value = ctx.series.bdcOperations![bdcLine.field][i] ?? null;
            return { value, basis: 'reported', formula: bdcLine.label, inputs: [], notes: [], ...(value === null ? { reason: `缺${bdcLine.label}` } : {}) };
          })
        : metricSeries(ctx, id);
      const values = results.map((result) => result.value);
      let latestIndex: number | null = null;
      for (let i = count - 1; i >= 0; i--)
        if (values[i] !== null) {
          latestIndex = i;
          break;
        }
      const comparable = comparableValues(results);
      const changes = comparable.map((_, index) => yoy(comparable, ends, index, def.unit, def.id, ctx.series));
      // CAGR only where growth means something; ratios and the sign-flipping non-operating line get an average.
      const ratio = def.unit === 'pct' || def.unit === 'times' || id === 'nonOperatingIncome';
      metrics[id] = {
        id,
        label: def.label,
        title: id === 'eps' && results.some((item) => item.basis === 'restated') ? restatedEpsLabel(history) : def.label,
        unit: def.unit,
        results,
        values,
        changes,
        window,
        latestIndex,
        yoy: latestIndex === null ? null : changes[latestIndex]!,
        cagr: ratio ? null : windowCagr(comparable, ends, window, kind === 'quarterly' ? quarters : undefined, id, ctx.series),
        average: ratio ? windowAverage(values, window) : null,
      };
    }
  return { kind, epsBasis, labels, metrics, latestSecQuarterSupplement: ctx.series.secQuarterSupplement?.at(-1), ...(ctx.series.bdcOperations ? { bdc: true as const } : {}) };
}

/**
 * The dollar view of a statement: amounts and EPS in dollars, ratios as filed. Two rates in one formula (income at the
 * average, balance sheet at the closing rate) would otherwise move ROE and the like without anything having happened.
 */
export function usdView(filed: FinancialsView, usd: FinancialsView, currency: string): FinancialsView {
  const metrics = { ...usd.metrics };
  for (const id of Object.keys(metrics) as MetricId[])
    if (metrics[id].unit === 'pct' || metrics[id].unit === 'times') metrics[id] = { ...filed.metrics[id], currency };
    else metrics[id] = { ...metrics[id], results: metrics[id].results.map((result, i) =>
      result.value === null && filed.metrics[id].values[i] !== null ? { ...result, reason: '沒有這段期間的官方匯率' } : result) };
  return { ...usd, metrics };
}

// ------------------------------------------------------------------ key metrics (first screen)

export const KEY_METRIC_IDS: readonly MetricId[] = [
  'revenue',
  'grossProfit',
  'netIncome',
  'eps',
  'grossMargin',
  'operatingMargin',
  'netMargin',
];
/** Mini bars per key metric: the latest eight periods. */
export const KEY_SPARK_PERIODS = 8;

export interface KeyTile {
  id: MetricId;
  label: string;
  unit: MetricUnit;
  /** Value at the shared latest period; null when this metric has no value there. */
  value: number | null;
  /** How the value was obtained at the latest period (derived shows 「推算」). */
  basis: Basis | null;
  /** A subtracted EPS that another calculation does not agree with: 「可能不準」. */
  doubtful?: boolean;
  /** Why it is missing (shown as the tooltip and under the dash). */
  reason: string | null;
  /** YoY at the shared latest period (growth for money and EPS, percentage points for ratios). */
  change: ChangeResult | null;
  /** Up to KEY_SPARK_PERIODS periods ending at the shared latest period, oldest first. */
  spark: { index: number; value: number | null }[];
}

export interface KeySummary {
  /** The newest period any key metric has a value for (null when none does). */
  index: number | null;
  tiles: KeyTile[];
}

/** Annual filers can have one or two interim balance sheets but no usable quarterly income statement. */
export function annualHeadlines(history: FinancialHistory): boolean {
  const q = history.quarterly;
  return history.foreignReporter && q.end.length <= 2 &&
    !q.end.some((_, i) => q.values.revenue[i] != null && q.values.netIncome[i] != null);
}

export function overviewPeriod(history: FinancialHistory, current: FinancialsView, annual: FinancialsView): FinancialsView {
  return current.kind === 'quarterly' && annualHeadlines(history) &&
    (annual.metrics.revenue.latestIndex !== null || annual.metrics.netIncome.latestIndex !== null) ? annual : current;
}

/** Summarise the actual usable years, not all of the issuer's annual statements as if they had ROIC. */
export function annualRoicSummary(history: FinancialHistory, annual: FinancialsView) {
  const metric = annual.metrics.roic;
  if (!annualHeadlines(history)) {
    const count = metric.average?.count ?? 0;
    return { value: metric.average?.value ?? null, note: count ? `年度 · ${count} 年平均` : '不適用或無資料' };
  }
  const reasons = new Map<string, number>();
  const data = history.annual.values;
  const valid = metric.window.filter(i => {
    const prev = yearAgoIndex(history.annual.end, i);
    const needed = [data.operatingIncomeReported[i] == null && data.operatingIncome[i] == null ? '營業利益' : '',
      data.equity[i] == null ? '股東權益' : '',
      data.totalDebt[i] == null || (prev != null && data.equity[prev] != null && data.totalDebt[prev] == null) ? '有息負債（期初或期末）' : ''].filter(Boolean);
    const reason = needed.length ? `缺${needed.join('、')}` : metric.values[i] == null
      ? (metric.results[i]?.reason?.includes('投入資本') ? '投入資本非正' : '無可用數值') : '';
    if (reason) reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
    return !reason;
  });
  const result = windowAverage(metric.values, valid);
  const why = [...reasons].map(([reason, n]) => `${n} 年${reason}`).join('；');
  return { value: result.value, note: `年度 · ${metric.window.length} 年中 ${result.count} 年可計算${why ? `；${why}` : ''}` };
}

/** All tiles show the same period so the headline row never mixes quarters: the newest period with data. */
function latestMetricIndex(view: FinancialsView, ids: readonly MetricId[]): number | null {
  let index: number | null = null;
  for (const id of ids) {
    const latest = view.metrics[id].latestIndex;
    if (latest !== null && (index === null || latest > index)) index = latest;
  }
  return index;
}

const keyIds = (view: FinancialsView) => (view.bdc ? BDC_METRIC_IDS : KEY_METRIC_IDS);
const stripIds = (view: FinancialsView) => (view.bdc ? BDC_METRIC_IDS : STRIP_METRIC_IDS);

export function keySummary(view: FinancialsView, index = latestMetricIndex(view, keyIds(view))): KeySummary {
  const tiles = keyIds(view).map((id): KeyTile => {
    const data = view.metrics[id];
    if (index === null)
      return { id, label: data.label, unit: data.unit, value: null, basis: null, reason: '沒有可用的期別', change: null, spark: [] };
    const value = data.values[index] ?? null;
    const spark = windowIndices(index + 1, KEY_SPARK_PERIODS).map((i) => ({ index: i, value: data.values[i] ?? null }));
    return {
      id,
      label: data.label,
      unit: data.unit,
      value,
      basis: data.results[index]?.basis ?? null,
      ...(data.results[index]?.doubtful ? { doubtful: true } : {}),
      reason: value === null ? (data.results[index]?.reason ?? '沒有資料') : null,
      change: data.changes[index] ?? null,
      spark,
    };
  });
  return { index, tiles };
}

function signText(label: NonNullable<ChangeResult['label']>): ChipText {
  return { text: label, tone: label === '轉盈' ? 'up' : label === '續虧' || label === '轉虧' ? 'down' : 'flat' };
}

/** Statement table cell in YoY mode: 「+12.3%」, or 轉盈 / 續虧 / 轉虧 when the base sign flips, or the dash. */
export function changeCellText(change: ChangeResult | null): ChipText {
  if (!change) return { text: '—', tone: 'flat' };
  if (change.label) return signText(change.label);
  if (change.value === null) return { text: '—', tone: 'flat' };
  return { text: signed(change.value, 1, change.mode === 'diff' ? ' 個百分點' : '%'), tone: toneClass(change.value) };
}

/** 「年增 +12.3%」 for money and EPS, 「年增 +1.3 個百分點」 for margins; 轉盈 / 續虧 / 轉虧 when the base sign flips. */
export function keyChangeText(change: ChangeResult | null): ChipText {
  if (!change) return { text: '年增 —', tone: 'flat' };
  if (change.value === null && change.label) return signText(change.label);
  if (change.value === null) return { text: '年增 —', tone: 'flat' };
  const tone = toneClass(change.value);
  if (change.mode === 'diff') return { text: `年增 ${signed(change.value, 1, ' 個百分點')}`, tone };
  if (change.label === '轉虧') return { text: `轉虧 ${signed(change.value, 1, '%')}`, tone };
  return { text: `年增 ${signed(change.value, 1, '%')}`, tone };
}

// ------------------------------------------------------------------ latest quarter strip and fold summaries

/** The strip head names the year-over-year comparison, so narrow margin cells can omit that repeated prefix. */
export function stripChangeText(change: ChangeResult | null): ChipText {
  if (!change || change.value === null) return keyChangeText(change);
  if (change.mode === 'diff') return { text: signed(change.value, 1, ' 個百分點'), tone: toneOf(change.value) };
  return keyChangeText(change);
}

/** The 「當季財報」 strip, in display order: EPS, revenue and the two margins. */
export const STRIP_METRIC_IDS: readonly MetricId[] = ['eps', 'revenue', 'grossMargin', 'netMargin'];

export interface StripCell {
  id: MetricId;
  label: string;
  /** 「6.11」「1,030億」「46.2」; 「—」 when the quarter has no value. */
  value: string;
  /** Unit (「美元」「億美元」「%」); empty when there is no value. Shown after the label, or after the value for %. */
  unit: string;
  /** 「年增 +12.3%」, 「年增 +1.3 個百分點」, 「轉盈」… or 「年增 —」. Same-quarter comparison, actual values only. */
  change: ChipText;
  /** Why the value is missing (tooltip). */
  reason: string | null;
  why?: string;
}

export interface QuarterStrip {
  /** Selected quarter; null when no displayed metric is available. */
  index: number | null;
  period: string | null;
  cells: StripCell[];
}

/** The newest quarter the strip shows, with EPS, revenue and both margins at that quarter (or a dash each). */
export function quarterStrip(view: FinancialsView, currency: string, index = latestMetricIndex(view, stripIds(view))): QuarterStrip {
  const cells = stripIds(view).map((id): StripCell => {
    const data = view.metrics[id];
    const value = index === null ? null : (data.values[index] ?? null);
    const scale = moneyScale(value === null ? [] : [value]);
    return {
      id,
      label: data.label,
      value: value === null ? '—' : formatValue(value, data.unit, scale),
      unit: value === null ? '' : unitText(data.unit, currency, scale),
      change: index === null ? { text: '年增 —', tone: 'flat' } : stripChangeText(data.changes[index] ?? null),
      reason: value === null ? (index === null ? (view.labels.length ? '這檔股票沒有可用的季度主要數字' : '這檔股票沒有季度資料') : (data.results[index]?.reason ?? '沒有資料')) : null,
      why: index === null ? undefined : data.results[index]?.why,
    };
  });
  return { index, period: index === null ? null : (view.labels[index]?.long ?? null), cells };
}

/** Adds why the source has no such figure to each blank metric: 「缺營收：銀行只申報細項，沒有總營收」. */
export function explainView(view: FinancialsView, gaps: StatementGaps | null): FinancialsView {
  if (!gaps) return view;
  const ends = view.labels.map((label) => label.end);
  const metrics = Object.fromEntries(Object.entries(view.metrics).map(([id, data]) => [id, {
    ...data,
    results: data.results.map((result, index) => {
      const why = result.value === null ? gaps.why(view.kind, result.reason, ends, index) : null;
      return why ? { ...result, why, reason: `${result.reason}：${why}` } : result;
    }),
  }])) as Record<MetricId, MetricView>;
  return { ...view, metrics };
}

/** Share the same EPS-only fallback between the strip and quarterly key metrics. */
export function headlineQuarter(history: FinancialHistory, quarterly: FinancialsView) {
  const latest = quarterStrip(quarterly, history.currency);
  const bank = history.quality.issues.includes('financial-sector-format');
  // Apply the same structural exclusion when looking for a complete prior quarter.
  const noGrossProfit = history.quarterly.values.grossProfit.every(value => value === null);
  const grossMarginUnavailable = quarterly.metrics.grossMargin.latestIndex === null && (bank || noGrossProfit);
  let strip = latest;
  if (history.market === 'US' && latest.index !== null && quarterly.metrics.eps.values[latest.index] != null
      && latest.cells.every(cell => cell.id === 'eps' || cell.value === '—')) {
    for (let i = latest.index - 1; i >= 0; i--) {
      if (STRIP_METRIC_IDS.every(id => (id === 'grossMargin' && grossMarginUnavailable) || quarterly.metrics[id].values[i] != null)) {
        strip = quarterStrip(quarterly, history.currency, i);
        break;
      }
    }
  }
  return { latest, strip, bank, grossMarginUnavailable };
}

/** Folded-card line for the key metrics: 「FY2025 Q4：營收 1,205億美元、淨利 …、EPS 2.53美元」. */
export function keyMetricsSummary(view: FinancialsView, currency: string, summary = keySummary(view)): string {
  if (summary.index === null) return '沒有可用的期別';
  const text = (id: MetricId) => {
    const tile = summary.tiles.find((item) => item.id === id);
    if (!tile || tile.value === null) return '—';
    const scale = moneyScale([tile.value]);
    return `${formatValue(tile.value, tile.unit, scale)}${unitText(tile.unit, currency, scale)}`;
  };
  if (view.bdc) return `${view.labels[summary.index]?.long ?? ''}：投資總收入 ${text('revenue')}`;
  return `${view.labels[summary.index]?.long ?? ''}：EPS ${text('eps')}、營收 ${text('revenue')}`;
}

export function cagrPeriods(result: CagrResult | null, labels: readonly PeriodLabel[]): string | null {
  if (result?.value == null || !result.from || !result.to) return null;
  const period = (end: string) => labels.find((label) => label.end === end)?.long ?? end;
  return `${period(result.from)} – ${period(result.to)}`;
}

/** The card reports its own latest metric, not the date of the newest headline card. */
export function metricPeriodText(view: FinancialsView, id: MetricId): string | null {
  const index = view.metrics[id].latestIndex;
  const latest = view.labels.at(-1);
  if (!latest) return null;
  const shown = index === null ? null : view.labels[index];
  if (shown === latest) return shown.long;
  const isCashFlow = METRIC_GROUPS.find(group => group.id === 'cashFlow')?.metrics.includes(id);
  const basis = view.latestSecQuarterSupplement
    ? isCashFlow ? 'SEC 補值尚無可驗證的單季數值（不以累計替代）' : 'SEC 補值尚未涵蓋此欄位'
    : shown ? '此欄位尚無資料' : '此欄位無資料';
  return shown ? `${latest.long} ${basis}，顯示 ${shown.long}` : `${latest.long}：${basis}`;
}

/** Folded-card line for the summary chips: 「營收 CAGR +6.1% · EPS CAGR +7.0% · 平均 ROIC 22.4%」 (annual window). */
export function summaryChipsLine(annual: FinancialsView, roic = annual.metrics.roic.average?.value): string {
  const growth = (id: MetricId) => {
    const result = annual.metrics[id].cagr;
    return result?.value === null || !result ? '—' : signed(result.value, 1, '%');
  };
  return `營收 CAGR ${growth('revenue')} · EPS CAGR ${growth('eps')}${cagrPeriods(annual.metrics.eps.cagr, annual.labels) ? `（${cagrPeriods(annual.metrics.eps.cagr, annual.labels)}）` : ''} · 平均 ROIC ${roic === null || roic === undefined ? '—' : `${formatNumber(roic, 1)}%`}`;
}

/**
 * Summarize up to two metrics from the newest period with data in this card.
 * Every amount shares the period label at the end of the line.
 */
export function cardSummaryLine(view: FinancialsView, ids: readonly MetricId[], currency: string): string {
  const index = Math.max(-1, ...ids.map((id) => view.metrics[id].latestIndex ?? -1));
  if (index < 0) return '沒有可用的數字';
  const parts: string[] = [];
  for (const id of ids) {
    const data = view.metrics[id];
    const value = data.values[index];
    if (value === null || value === undefined) continue;
    const scale = moneyScale([value]);
    parts.push(`${data.label} ${formatValue(value, data.unit, scale)}${unitText(data.unit, currency, scale)}`);
    if (parts.length === 2) break;
  }
  return `${parts.join('、')}（${view.labels[index]!.long}）`;
}

// ------------------------------------------------------------------ numbers

export interface MoneyScale {
  divisor: number;
  /** 億 or 兆 (1 兆 = 10,000 億). */
  unit: '億' | '兆';
}
/** 億 by default; 兆 once the largest magnitude reaches 1 兆, so labels stay short (TSMC revenue 2.89 兆). */
export function moneyScale(values: readonly (number | null)[]): MoneyScale {
  const max = Math.max(0, ...values.map((value) => (value === null ? 0 : Math.abs(value))));
  return max >= 1e12 ? { divisor: 1e12, unit: '兆' } : { divisor: 1e8, unit: '億' };
}

/** Decimals for a set of numbers already in display units: same precision for every bar of a chart. */
export function digitsFor(values: readonly (number | null)[], unit: MetricUnit): number {
  const max = Math.max(0, ...values.map((value) => (value === null ? 0 : Math.abs(value))));
  if (unit === 'pct') return max >= 100 ? 0 : 1;
  if (unit === 'times') return max >= 100 ? 0 : max >= 10 ? 1 : 2;
  return max >= 100 ? 0 : max >= 10 ? 1 : 2;
}

const numberFormats = new Map<number, Intl.NumberFormat>();
export function formatNumber(value: number, digits: number): string {
  let format = numberFormats.get(digits);
  if (!format) {
    format = new Intl.NumberFormat('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
    numberFormats.set(digits, format);
  }
  // Avoid "-0.0".
  const rounded = Number(value.toFixed(digits));
  return format.format(rounded === 0 ? 0 : rounded);
}

const CURRENCY_NAMES: Record<string, string> = { USD: '美元', TWD: '元', JPY: '日圓', EUR: '歐元', CNY: '人民幣', HKD: '港元' };
/** 「億美元」「億元」「億 DKK」 for amounts; 「美元」「元」「DKK」 for EPS. */
export function unitText(unit: MetricUnit, currency: string, scale?: MoneyScale): string {
  const name = CURRENCY_NAMES[currency];
  if (unit === 'money') return name ? `${scale?.unit ?? '億'}${name}` : `${scale?.unit ?? '億'} ${currency}`;
  if (unit === 'eps') return name ?? currency;
  return unit === 'pct' ? '%' : '倍';
}

/** Units of the exact displayed EPS row, without deriving a ratio or converting prices. */
export function epsDenominator(history: FinancialHistory, kind: PeriodKind, index: number): 'ADR' | 'GDS' | '普通股' | null {
  const series = history[kind];
  const field = series.values.epsDiluted[index] != null ? 'epsDiluted' : 'epsBasic';
  if (series.values[field][index] == null) return null;
  if (history.market === 'TW') return '普通股';
  if (history.adrRatio?.underlying === 'direct') return '普通股';
  if (history.adrRatio?.periodScoped && !series.filedListedEps?.[index]?.[field]) return null;
  if (history.adrRatio?.underlying === 'cpo') return 'GDS';
  if (history.adrRatio) return 'ADR'; // Published ratios include verified 1:1 ADRs.
  const source = series.fieldSrc?.[index]?.[field] ?? series.src[index];
  if (source === 'yahoo' && history.quality.issues.includes('eps-yahoo-only')) return 'ADR';
  if (source === 'sec' && (history.foreignReporter || history.quality.issues.includes('foreign-filer'))) return '普通股';
  return null;
}

export function epsUnitText(history: FinancialHistory, kind: PeriodKind, index: number): string {
  const unit = unitText('eps', history.currency), denominator = epsDenominator(history, kind, index);
  return denominator ? `${unit}／${denominator}` : unit;
}

/** A generic footnote may describe a denominator only when it is true of all available EPS in scope. */
export function usesOrdinaryEps(history: FinancialHistory, kind: PeriodKind): boolean {
  const series = history[kind];
  const rows = series.end.flatMap((_end, index) =>
    series.values.epsDiluted[index] != null || series.values.epsBasic[index] != null
      ? [epsDenominator(history, kind, index)] : []);
  return rows.length > 0 && rows.every(denominator => denominator === '普通股');
}

/** Values of one chart / table row converted to display units. */
export function displayValues(values: readonly (number | null)[], unit: MetricUnit, scale: MoneyScale): (number | null)[] {
  return values.map((value) => (value === null ? null : unit === 'money' ? value / scale.divisor : value));
}

/** Headline text, e.g. `3,930` (億美元), `6.11` (美元), `46.2` (%), `0.53` (倍). */
export function formatValue(value: number | null, unit: MetricUnit, scale: MoneyScale): string {
  if (value === null) return '—';
  const shown = unit === 'money' ? value / scale.divisor : value;
  return formatNumber(shown, digitsFor([shown], unit));
}

/** Exact amount with thousands separators (detail panel), e.g. `393,000,000,000`. */
export function formatExact(value: number | null, unit: MetricUnit): string {
  if (value === null) return '—';
  if (unit === 'money') return formatNumber(value, 0);
  if (unit === 'eps') return formatNumber(value, 2);
  return formatNumber(value, unit === 'pct' ? 2 : 2);
}

export interface ChipText {
  text: string;
  tone: 'up' | 'down' | 'flat';
}
const signed = (value: number, digits: number, suffix: string) => `${value > 0 ? '+' : ''}${formatNumber(value, digits)}${suffix}`;
const toneOf = (value: number | null): ChipText['tone'] =>
  value === null || Math.abs(value) < 1e-9 ? 'flat' : value > 0 ? 'up' : 'down';

/** 「YoY +2.1%」, 「YoY +1.3 個百分點」, 「轉盈」… */
export function yoyText(change: ChangeResult | null, unit: MetricUnit): ChipText {
  if (!change) return { text: 'YoY —', tone: 'flat' };
  if (change.value === null && change.label) return signText(change.label);
  if (change.value === null) return { text: 'YoY —', tone: 'flat' };
  const suffix = change.mode === 'growth' ? '%' : unit === 'pct' ? ' 個百分點' : unit === 'times' ? '倍' : '';
  const text = `YoY ${signed(change.value, unit === 'times' ? 2 : 1, suffix)}`;
  return { text: change.label === '轉虧' ? `轉虧 ${text.slice(4)}` : text, tone: toneOf(change.value) };
}

/** 「CAGR +6.1%（9 年）」 or the reason it is not computed. */
export function cagrText(result: CagrResult | null): ChipText {
  if (!result) return { text: 'CAGR —', tone: 'flat' };
  if (result.value === null) return { text: result.reason?.endsWith('無法計算') ? result.reason + ' CAGR' : 'CAGR —', tone: 'flat' };
  return { text: `CAGR ${signed(result.value, 1, '%')}（${formatNumber(result.years ?? 0, 0)} 年）`, tone: toneOf(result.value) };
}

export function averageText(average: { value: number | null; count: number } | null, unit: MetricUnit, currency = 'USD', kind: PeriodKind = 'quarterly'): ChipText {
  if (!average || average.value === null) return { text: '平均 —', tone: 'flat' };
  const window = `${average.count} ${kind === 'annual' ? '年' : '季'}平均`;
  if (unit === 'money' || unit === 'eps') {
    const scale = moneyScale([average.value]);
    return { text: `${window} ${formatValue(average.value, unit, scale)}${unitText(unit, currency, scale)}`, tone: 'flat' };
  }
  return { text: `${window} ${formatNumber(average.value, unit === 'times' ? 2 : 1)}${unit === 'pct' ? '%' : '倍'}`, tone: 'flat' };
}

// ------------------------------------------------------------------ notes

/** Plain-Chinese explanations of quality.issues codes. */
export const ISSUE_TEXT: Record<string, string> = {
  'mixed-basis': '部分欄位未在重編申報中提供，保留既有數值；同列包含不同申報基準。',
  'quarterly-as-reported': '年度已重編，但缺少同基準季度資料；季度與 Q4 EPS 保留原申報值。',
  'short-history': '年度資料少於 4 年，成長率與平均值僅供參考。',
  'financial-sector-format': '金融業財報格式：沒有毛利與營業利益，毛利率、營業利益率、業外損益、ROIC、利息保障倍數不適用。',
  'missing-cashflow': '缺少部分現金流量表資料（營業現金流或資本支出），自由現金流可能無法計算。',
  'missing-balance': '缺少部分資產負債表資料（權益、負債或現金），ROE、ROIC、負債比可能無法計算。',
  'split-adjusted': '股票分割前的期別已把 EPS 與股數還原成分割後的基準。',
  'foreign-currency': '財報幣別與股價交易幣別不同，比較本益比時要換算匯率。',
  restated: '部分期別的營收或淨利曾被公司重編（新舊差異超過 2%），本頁採用最新數字。',
  'quarter-annual-mismatch': '同一會計年度四季加總與年度數字差異超過 5%，季度數字請小心解讀。',
  'quarterly-ytd-suspected': '季度數字疑似為「年初至今累計」而非單季，未自動拆解，季度圖可能失真。',
  'negative-equity': '有期別股東權益為負（常見於大量買回庫藏股或累積虧損），該期 ROE 與負債權益比不計算。',
  'capex-sign': '資本支出的正負號已校正為「流出為正」。',
  'yahoo-differs': '部分期別 Yahoo 與官方申報（SEC 或 FinMind）的數字差異超過 2%，本頁保留官方申報值。',
  'q4-derived': '第四季數字由「全年減前三季」推算，不是公司單獨公布的單季值。',
  'q4-eps-from-shares': '部分第四季 EPS 以第四季淨利 ÷ 推算的第四季加權股數估算（年度股數 × 4 − 前三季股數），誤差多在 5% 內',
  'eps-inconsistent': 'EPS 與「淨利 ÷ 股數」對不起來，可能有特別股、分割或口徑差異。',
  'debt-approx': '有息負債為近似值：Yahoo 的 TotalDebt，或 FinMind 的短期借款、長期借款與應付公司債（含一年內到期）加總，不含租賃負債，負債比與 ROIC 為近似值。',
  'debt-missing': '有息負債科目在官方資料中找不到，負債比與 ROIC 不計算。',
  'eps-annual-summed': '年度 EPS 為四季 EPS 加總（與公司年報的全年 EPS 可能有一分上下的差異），年度 EPS 的年增率請小心解讀。',
  'foreign-filer': '外國發行人（如 ADR）：EPS 為每普通股，不是每 ADR。',
  'currency-changed': '財報幣別曾經變更，較早期別與最新期別的幣別可能不同，跨期比較請小心。',
  ifrs: '外國發行人以 IFRS 申報（SEC 20-F／40-F），科目由 SEC 事實對照而來；淨利與權益以歸屬母公司為準，缺欄位留空、不推算。',
  'ifrs-fallback': '部分期別缺歸屬母公司的淨利或權益，改用含非控制權益的合併數，跨期比較請小心。',
  'foreign-gaap': '外國發行人以美國一般公認會計原則（US GAAP）申報（SEC 20-F／40-F 年報、6-K 或 10-Q 季報），科目由 SEC 事實對照而來；淨利與權益以歸屬母公司為準。部分科目不一定能和其他公司直接比較，缺欄位留空、不推算。',
  'foreign-gaap-fallback': '部分期別缺歸屬母公司的淨利或權益，改用含非控制權益的合併數，跨期比較請小心。',
  'adr-eps-rescaled': 'SEC 的每股 EPS 與股數已依 ADR 換算（與 Yahoo 同為每 ADR 基準），口徑見財報頁說明。',
  'eps-yahoo-only': 'SEC 的每股 EPS 與 Yahoo 的每 ADR EPS 無法確認換算比例，EPS 與股數只採 Yahoo（每 ADR），較早年度沒有 EPS。',
};
export const issueText = (code: string) => ISSUE_TEXT[code] ?? `其他資料提示（${code}）。`;

const SOURCE_NAMES = {
  sec: 'SEC EDGAR', finmind: '公開資訊觀測站（FinMind）', mops: '公開資訊觀測站（MOPS）', yahoo: 'Yahoo Finance', issuer: '發行人合併財報', estimated: '依申報普通股淨利與加權稀釋股數推算',
} as const;

/** Short source name of one period (the statement table's 來源 row and the detail card). */
export const SOURCE_LABEL: Record<PeriodSource, string> = { sec: 'SEC', finmind: 'FinMind', mops: 'MOPS', yahoo: 'Yahoo', issuer: '發行人財報', estimated: '推算' };

const FIELD_ORIGINS = ['yahoo', 'mops', 'sec', 'finmind', 'issuer', 'estimated'] as const;

function fieldsFrom(series: FinancialHistory[PeriodKind], index: number, origin: PeriodSource): string[] {
  if (origin === series.src[index]) return [];
  return Object.entries(series.fieldSrc?.[index] ?? {}).filter(([field, source]) =>
    source === origin && series.values[field as keyof typeof series.values]?.[index] != null,
  ).map(([field]) => field);
}

/** Supplemented fields have their own source. */
export function periodSourceText(series: FinancialHistory[PeriodKind], index: number): string {
  const source = series.src[index] ?? 'yahoo';
  const supplements = FIELD_ORIGINS.filter((origin) => fieldsFrom(series, index, origin).length)
    .map((origin) => ` ＋ ${SOURCE_LABEL[origin]} 欄位回補`);
  return SOURCE_LABEL[source] + supplements.join('');
}

/** 「資料來源：SEC EDGAR（FY2015–FY2020）＋ Yahoo Finance（FY2021–FY2024）」 */
export function provenanceText(history: FinancialHistory, kind: PeriodKind): string {
  const series = history[kind];
  if (!series.end.length) return '資料來源：—';
  const labels = periodLabels(history, kind);
  const labelOf = new Map(labels.map((label) => [label.end, label.long]));
  const spans = provenance(series, labels.map(({ fy, fq }) => fq === null ? fy : fy * 4 + fq));
  const parts = spans.map((span) => {
    const name = SOURCE_NAMES[span.source];
    if (spans.length === 1) return name;
    const from = labelOf.get(span.from) ?? span.from;
    const to = labelOf.get(span.to) ?? span.to;
    return `${name}（${from === to ? from : `${from}–${to}`}）`;
  });
  const details = FIELD_ORIGINS.flatMap((origin) => {
    const overrides = series.end.flatMap((end, index) => {
      const fields = fieldsFrom(series, index, origin).map((field) => FIELD_LABELS[field as keyof typeof FIELD_LABELS] ?? field);
      return fields.length ? [`${labelOf.get(end) ?? end}：${fields.join('、')}`] : [];
    });
    return overrides.length ? [`${SOURCE_NAMES[origin]} ${kind === 'annual' ? '年度' : '季度'}欄位回補（${overrides.join('；')}）`] : [];
  });
  return `資料來源：${parts.join(' ＋ ')}${details.length ? `；${details.join('；')}，其餘欄位依原列來源` : ''}`;
}

/** A whole number as is; any other factor to two decimals (「2.50」). */
const factorText = (factor: number) => (Number.isInteger(factor) ? String(factor) : factor.toFixed(2));

/**
 * Basis note for a foreign reporter whose SEC EPS were put on the ADR basis (adrRatio epsFactor k ≠ 1).
 * Null without an adrRatio, and for k = 1 (one ADR is one ordinary share: nothing to explain).
 */
export function adrEpsNote(history: FinancialHistory): string | null {
  if (!history.adrRatio || history.adrRatio.underlying === 'direct') return null;
  if (history.adrRatio.underlying === 'cpo') return '已核對的每股盈餘以每單位 GDS 計，依申報的 CPO 組合與各期比例換算。';
  if (history.adrRatio.periodScoped) return '已核對的每股盈餘以每單位 ADR 計，使用各期申報與分割紀錄，不把目前的比例套用到所有年度。';
  if (history.adrRatio.epsFactor === 1) return null;
  return `EPS 以每單位 ADR 計（1 ADR ＝ ${factorText(history.adrRatio.epsFactor)} 股普通股，由 SEC 每股數字換算）`;
}

/** How a bank's revenue was obtained when it files only the two lines; null when none of the periods (or not `index`) needs it. */
export function bankRevenueNote(history: FinancialHistory, kind: PeriodKind, index?: number): string | null {
  const marks = history[kind].bankRevenue;
  if (!(index === undefined ? marks?.includes(true) : marks?.[index])) return null;
  return '銀行營收＝淨利息收入＋非利息收入（公司只申報細項，由本站相加）。';
}

/** What this site added up itself in the period (index) or anywhere in the series, else null. */
export function addedUpNote(history: FinancialHistory, kind: PeriodKind, index?: number): string | null {
  const marks = history[kind].addedEps;
  const eps = index === undefined ? marks?.includes(true) : marks?.[index];
  const note = `${bankRevenueNote(history, kind, index) ?? ''}${eps
    ? `${index === undefined ? '部分期別的 ' : ''}EPS＝持續營業＋停業部門（公司分兩筆申報，由本站相加）。` : ''}`;
  return note || null;
}

/** The same for the one quarter a card shows. */
export function q4DifferenceCaption(history: FinancialHistory, index: number): string | null {
  const mark = history.quarterly.q4EpsDifference?.[index];
  return mark ? `EPS ${mark === 'doubtful' ? '可能不準：' : ''}由全年減前三季推算，還沒取得公司公布的數字。` : null;
}

/** What the marks of a subtracted fourth-quarter EPS mean, when the table has any. */
export function q4DifferenceNote(history: FinancialHistory, kind: PeriodKind): string | null {
  const marks = history[kind].q4EpsDifference;
  if (!marks) return null;
  return `有虛線底線的第四季 EPS 是全年減前三季推算的，取得公司公布的數字後會自動換掉${marks.includes('doubtful')
    ? '；標「可能不準」的，是和「淨利 ÷ 股數」的結果差距偏大，會最先換' : ''}。`;
}

/** Fiscal years whose four quarters do not add up to the year (over 1%), newest first: a line per year. */
export function quarterSumGaps(history: FinancialHistory): { year: string; text: string }[] {
  const { annual, quarterly } = history;
  const rows = new Map<number, Map<number, number>>();
  const repeated = new Set<number>();
  quarterly.end.forEach((_end, index) => {
    const fy = quarterly.fy[index] ?? null, fq = quarterly.fq[index] ?? null;
    if (fy === null || fq === null) return;
    const year = rows.get(fy) ?? new Map<number, number>();
    if (year.has(fq)) repeated.add(fy);
    rows.set(fy, year.set(fq, index));
  });
  const labels = periodLabels(history, 'annual');
  return annual.end.flatMap((_end, index) => {
    const fy = annual.fy[index] ?? null, quarters = fy === null ? undefined : rows.get(fy);
    // A changed fiscal year end leaves two rows for one quarter or one year: nothing to compare.
    if (fy === null || quarters?.size !== 4 || repeated.has(fy) || annual.fy.filter(other => other === fy).length > 1) return [];
    const parts = ([['revenue', '營收'], ['netIncome', '淨利']] as const).flatMap(([field, name]) => {
      const total = annual.values[field][index] ?? null;
      const values = [...quarters.values()].map(at => quarterly.values[field][at] ?? null);
      if (total === null || values.some(value => value === null)) return [];
      const sum = values.reduce<number>((a, b) => a + b!, 0);
      if (Math.abs(sum - total) <= Math.abs(total) * 0.01) return [];
      const { divisor, unit } = Math.max(Math.abs(sum), Math.abs(total)) < 1e7 ? { divisor: 1e4, unit: '萬' } : moneyScale([sum, total]);
      const digits = digitsFor([sum / divisor, total / divisor], 'money');
      const first = annual.firstReported?.[index]?.[field];
      const original = first === undefined ? '' : `（當年原本申報 ${formatNumber(first / divisor, digits)}${unit}，之後重編）`;
      return [`${name}四季共 ${formatNumber(sum / divisor, digits)}${unit}、全年 ${formatNumber(total / divisor, digits)}${unit}${original}`];
    });
    return parts.length ? [{ year: labels[index]!.long, text: parts.join('；') }] : [];
  }).reverse();
}

/** Honest depth line for the page head: how much history there is now and that it grows each quarter. */
export function depthText(history: FinancialHistory, kind: PeriodKind): string {
  const series = history[kind];
  const count = series.end.length;
  const labels = periodLabels(history, kind);
  const first = labels[0]?.long ?? '';
  if (kind === 'quarterly') return `目前 ${count} 季（${first} 起）；之後每季自動累積。`;
  const years = count;
  if (hasSecHistory(history)) return `含 SEC 申報歷史，共約 ${years} 年（${first} 起）；之後每季自動累積。`;
  if (series.src.includes('mops') || series.fieldSrc?.some((sources) => Object.values(sources).includes('mops'))) {
    return `含公開資訊觀測站（MOPS）申報歷史，共約 ${years} 年（${first} 起）；之後每季自動累積。`;
  }
  if (hasFinmindHistory(history)) return `含 FinMind（公開資訊觀測站）申報歷史，共約 ${years} 年（${first} 起）；之後每季自動累積。`;
  return `目前約 ${years} 年（${first} 起）；Yahoo 只回溯約 4 年，之後每季自動累積。`;
}

/** Card subtitle saying which operating income line the latest value used. */
export function oiFieldText(result: MetricResult | undefined): string | null {
  if (!result?.oiField) return null;
  return '營業利益優先採列示欄，缺漏時採一般欄';
}

/** 「FY2024 營收：1,000億 → 1,030億（重編）」 for the quality panel. */
export function revisionText(history: FinancialHistory, revision: Revision): string {
  const label = periodLabels(history, revision.period).find((item) => item.end === revision.end)?.long ?? revision.end;
  const per = revision.field === 'epsDiluted' || revision.field === 'epsBasic';
  const shares = revision.field === 'dilutedShares';
  const amount = (value: number | null) => {
    if (value === null) return '—';
    if (per) return formatNumber(value, 2);
    if (shares) return `${formatNumber(value / 1e8, 2)}億股`;
    const scale = moneyScale([value]);
    return `${formatNumber(value / scale.divisor, 2)}${scale.unit}`;
  };
  const official = hasFinmindHistory(history) && !hasSecHistory(history) ? 'FinMind' : 'SEC';
  const kind = revision.kind === 'restated' ? '重編' : `保留 ${official} 值，Yahoo 不同`;
  return `${label} ${FIELD_LABELS[revision.field]}：${amount(revision.old)} → ${amount(revision.new)}（${kind}）`;
}
