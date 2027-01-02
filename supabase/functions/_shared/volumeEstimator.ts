import {
  TAIWAN_INDEX_EXCHANGES, getMarketProfile, marketDateTime, sessionDate, type MarketProfile,
} from './marketProfile.ts';
import {
  MarketSpecialDayCalendar, specialDayLabel, STANDARD_SLOTS, type DayClassification,
  type EstimatorMarket, type SpecialDayOptions, type VolumeTradingCalendar,
} from './marketSpecialDayCalendar.ts';

export interface EstimatorMarketConfig {
  gamma: number;
  eta: number;
  earlyNoiseBefore: string;
  /** TW in lots of 1,000 shares; US in shares. The share threshold never applies to turnover. */
  minMedianDailyVolume: number | null;
  minActiveBarRatio: number;
  enforceMinActiveBarRatio: boolean;
  /** Below either, the estimate is shown with a caution (same units as the two minimums above). */
  cautionMedianDailyVolume: number | null;
  cautionActiveBarRatio: number;
  /** Reserved for validated alert policies. No automatic volume alert is emitted here. */
  alertThresholdsByTime?: Readonly<Record<string, Readonly<{ expansion50?: number; expansion100?: number }>>>;
}

export const ESTIMATOR_CONFIG_BY_MARKET: Readonly<Record<EstimatorMarket, Readonly<EstimatorMarketConfig>>> = {
  // Round 3 Fugle policy (ecf8e78). Atlas builds the requested per-stock median curve;
  // copying the policy constants is not a performance claim about this new application.
  // The two minimums were 400 lots / 0.70. Replayed 2026-12-31 on 22 stocks (12 sessions each) with
  // untraded intervals counted as zero: from about 100 lots and half the intervals the median error at
  // 11:45 (6-18%) is close to that of large stocks (4-13%); below, it reaches 23-33%.
  TW: { gamma: 0.7, eta: 0.25, earlyNoiseBefore: '09:15', minMedianDailyVolume: 100,
    minActiveBarRatio: 0.50, enforceMinActiveBarRatio: true, cautionMedianDailyVolume: 400, cautionActiveBarRatio: 0.70 },
  // Native SIP study, run 50778487091, us_param_stability.csv: not_automatically_locked.
  // Inner-validation choices vary by time/fold. These are the requested defaults, NOT fitted constants.
  US: { gamma: 0.5, eta: 0.25, earlyNoiseBefore: '09:45', minMedianDailyVolume: null,
    minActiveBarRatio: 0.70, enforceMinActiveBarRatio: false, cautionMedianDailyVolume: null, cautionActiveBarRatio: 0.70 },
};

export type VolumeSource = 'fugle-regular-lots' | 'yahoo-us-rth' | 'fugle-index-turnover';
type Quantity = {metric: 'turnover'; unit: 'TWD'} | {metric?: never; unit?: never};
/** One authorized, version-compatible series for one symbol/market. Native five-minute START
 * timestamps, quantities in shares or explicitly tagged TWD. Unknown values must remain null (not zero).
 * An adapter must establish scope/units/finality before constructing this object: not a chart label. */
export type VolumeEvidence = Quantity & {
  symbol: string;
  market: EstimatorMarket;
  source: VolumeSource;
  bars: readonly { time: number; volume: number | null }[];
  asOf: number;                // retrieval time (seconds)
  completedThrough: number;    // latest observable completed bar END, never inferred from quote price
  /** Same-source historical retrieval failed; today's separately verified bars remain usable. */
  historyUnavailable?: boolean;
  /** Same volume instrument, in shares. Only independently confirmed completed daily candles;
   * historical pairs are selected by the normal-session 5m window, never by future dates. */
  dailyTotals?: Readonly<Record<string, number>>;
  untrustedDates?: readonly string[];
  closedSessions?: readonly string[]; // verified MARKET closures, not stock-specific holes
}
export type VolumeForecastStatus = 'special_day_skipped' | 'post_close' | 'insufficient_liquidity' |
  'trading_halted_or_locked' | 'early_noise' | 'ok' | 'unavailable';
export interface VolumeForecast {
  /** Both are present only for index forecasts. Legacy share forecasts retain their exact shape. */
  metric?: 'turnover';
  unit?: 'TWD';
  status: VolumeForecastStatus;
  statusReason: string;
  date: string;
  source: VolumeSource | null;
  timeKey: string | null;
  delayMinutes: number | null;
  currentCumVolume: number | null;
  estimatedFullDayVolume: number | null;
  /** Absent for legacy forecasts. The 5m cumulative and same-time ratios always stay unscaled. */
  dailyCalibration?: {factor: number; days: number};
  closeVolumeBasis?: 'daily' | 'estimated';
  refDate: string | null;
  refFullDayVolume: number | null;
  isRefDateRolledBack: boolean;
  refRollbackReason: string | null;
  vsRefRatio: number | null;
  vsRefChangePct: number | null;
  rvol20SameTime: number | null;
  vsRefSameTimeRatio: number | null;
  historicalProgressF: number | null;
  validHistoryDays: number;
  /** Latest (up to 20) normal sessions with at least one known native bucket; may differ from complete profile days. */
  densityHistoryDays?: number;
  activeBarRatio: number | null;
  lowDensityWarning: boolean;
  infoBadge: string | null;
}

export interface StrategyInput {
  market: EstimatorMarket; slot: number; currentCumVolume: number; refFullDayVolume: number;
  medianDailyVolume: number; historicalProgressF: number; gamma: number; eta: number;
}
/** A future coefficient table may use slot/market without changing the data or UI contract. */
export interface VolumeEstimatorStrategy { estimate(input: StrategyInput): number | null }
const clip = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

export class TwoALogPersistEstimator implements VolumeEstimatorStrategy {
  estimate({ currentCumVolume: v, refFullDayVolume: ref, medianDailyVolume: median,
    historicalProgressF: f, gamma, eta }: StrategyInput): number | null {
    if (![v, ref, median, f, gamma, eta].every(Number.isFinite) || v < 0 || ref <= 0 ||
      median <= 0 || f < 1e-4 || f > 1 || gamma <= 0 || eta < 0 || eta > 1) return null;
    const prior = Math.exp((1 - eta) * Math.log(median) + eta * Math.log(clip(ref, 0.5 * median, 3 * median)));
    const r = clip(v / (prior * f), 0.1, 15);
    const output = Math.max(v, v + prior * (1 - f) * r ** (f ** gamma));
    return Number.isFinite(output) ? output : null;
  }
}
const DEFAULT_STRATEGY = new TwoALogPersistEstimator();
const STEP = 300;
const WINDOW = 20;
const MIN_DAYS = 15;
const MAX_REF_DISTANCE = 5;
const MIN_PROGRESS = 1e-4;

// Missing time buckets are NEVER zero-filled here. A provider's explicit zero is a valid observation;
// an adapter that knows its source omits untraded intervals supplies those zeros itself.
interface BucketDay { open: number; values: (number | null | undefined)[] }
function groupObserved(e: VolumeEvidence, profile: MarketProfile, until: number): Map<string, BucketDay> {
  const result = new Map<string, BucketDay>();
  const slots = STANDARD_SLOTS[profile.market];
  const reject = new Set(e.untrustedDates);
  // Both target RTH intervals are strictly inside one UTC calendar date. Classify membership by
  // comparing the actual instant with this date's exchange-local regular open (including DST).
  // Thus extended rows around either midnight cannot be included. Resolve the zone once per date.
  const opens = new Map<number, { date: string; open: number }>();
  for (const bar of e.bars) {
    if (!Number.isSafeInteger(bar.time) || bar.time <= 0 || bar.time > 253402300799 || bar.time + STEP > until) continue;
    const utcDay = Math.floor(bar.time / 86400);
    let bounds = opens.get(utcDay);
    if (!bounds) {
      const date = new Date(bar.time * 1000).toISOString().slice(0, 10);
      bounds = { date, open: marketDateTime(date, profile.sessionOpenMinutes, profile) };
      opens.set(utcDay, bounds);
    }
    const { open, date } = bounds;
    const i = (bar.time - open) / STEP;
    if (!Number.isInteger(i) || i < 0 || i >= slots) continue;
    const day = result.get(date) ?? { open, values: [] };
    // A quantity conflict cannot erase independent evidence that this ticker reported a native
    // RTH timestamp, e.g. Black Friday when the calendar is briefly unavailable. Retain only the
    // date, NEVER the rejected quantities, for the skip decision; no ratio/actual will use them.
    result.set(date, day);
    if (reject.has(date)) continue;
    const value = bar.volume;
    // A duplicate is ambiguous even if both numbers agree. A missing/untrusted exact bucket
    // poisons the prefix from there onward, not a legitimate earlier observation.
    day.values[i] = day.values[i] !== undefined || value === null || !Number.isSafeInteger(value) || value < 0 ? null : value;
  }
  return result;
}
interface NormalDay { date: string; cum: readonly number[]; total: number }
function standardBounds(data: BucketDay, state: DayClassification, n: number): boolean {
  return state.kind === 'normal' && state.session?.open === data.open && state.session.close === data.open + n * STEP;
}
function completeNormalDay(date: string, data: BucketDay | undefined, slotCount: number,
  state: DayClassification): NormalDay | null {
  if (!data || data.values.length !== slotCount || !standardBounds(data, state, slotCount)) return null;
  const cum: number[] = [];
  let total = 0;
  for (const v of data.values) {
    if (v == null || !Number.isSafeInteger(total += v)) return null;
    cum.push(total);
  }
  return total > 0 ? { date, cum, total } : null;
}

export interface HistoricalVolumeProfile {
  validDays: number;
  medianDailyVolume: number | null;
  progress: readonly number[];
  medianCumVolume: readonly number[];
}
function median(values: number[]): number {
  values.sort((a, b) => a - b);
  const m = Math.floor(values.length / 2);
  return values.length % 2 ? values[m]! : (values[m - 1]! + values[m]!) / 2;
}
function validDaily(total: number | undefined): total is number {
  return total !== undefined && Number.isSafeInteger(total) && total > 0;
}
function dailyAnchor(days: readonly NormalDay[], ref: NormalDay | null, totals?: Readonly<Record<string, number>>) {
  if (!totals || !ref || !validDaily(totals[ref.date])) return null;
  const pairs = days.flatMap(d => {
    const total = totals[d.date];
    return validDaily(total) ? [{date: d.date, total, ratio: total / d.total}] : [];
  });
  if (pairs.length < MIN_DAYS) return null;
  const center = median(pairs.map(p => p.ratio));
  // Symmetric rejection: exactly triple or a third is already an incompatible scale.
  const valid = pairs.filter(p => p.ratio < center * 3 && p.ratio > center / 3);
  if (valid.length < MIN_DAYS || !valid.some(p => p.date === ref.date)) return null;
  return {factor: median(valid.map(p => p.ratio)), days: valid.length,
    medianDaily: median(valid.map(p => p.total)), refDaily: totals[ref.date]};
}
function buildHistory(days: readonly NormalDay[], slots: number): HistoricalVolumeProfile {
  const count = days.length;
  if (!count) return { validDays: 0, medianDailyVolume: null, progress: [], medianCumVolume: [] };
  const progress: number[] = [], medianCumVolume: number[] = [];
  for (let i = 0; i < slots; i++) {
    medianCumVolume.push(median(days.map(d => d.cum[i]!)));
    const f = median(days.map(d => d.cum[i]! / d.total));
    progress.push(i === slots - 1 ? 1 : clip(f, progress.at(-1) ?? MIN_PROGRESS, 1));
  }
  return { validDays: count, medianDailyVolume: median(days.map(d => d.total)), progress, medianCumVolume };
}
/** Keep one active symbol/market/date/feed IN MEMORY. No persistent or account-shared storage.
 * Intraday corrections and calendar changes invalidate by the exact selected days' cumulative
 * quantities (not timestamps alone). The cache can be warmed with yesterday's history before open. */
export class HistoricalVolumeProfileCache {
  private last?: { key: string; days: readonly NormalDay[]; profile: HistoricalVolumeProfile };
  clear(): void { this.last = undefined; }
  get(key: string, days: readonly NormalDay[], slots: number): HistoricalVolumeProfile {
    const old = this.last;
    if (old?.key === key && days.length === old.days.length && days.every((d, i) =>
      d.date === old.days[i].date && d.cum.length === old.days[i].cum.length && d.cum.every((v, j) => v === old.days[i].cum[j])))
      return old.profile;
    const profile = buildHistory(days, slots);
    // All NormalDay values are freshly constructed from primitive feed values, never caller arrays.
    this.last = { key, days, profile };
    return profile;
  }
}

export interface ForecastInput {
  symbol: string; day: string; now: number; evidence: VolumeEvidence | null; calendar: VolumeTradingCalendar;
  options?: SpecialDayOptions & { config?: Partial<EstimatorMarketConfig> };
  profileCache?: HistoricalVolumeProfileCache;
  strategy?: VolumeEstimatorStrategy;
  /** True only for a current, symbol-specific external halt/lock, not merely an unchanged price. */
  haltedOrLocked?: boolean;
  /** Feed/access/identity error from the adapter. Never present such errors as measured illiquidity. */
  unavailableReason?: string;
}
function emptyForecast(date: string): VolumeForecast {
  return { date, status: 'unavailable', statusReason: '', source: null, timeKey: null, delayMinutes: null,
    currentCumVolume: null, estimatedFullDayVolume: null, refDate: null, refFullDayVolume: null,
    isRefDateRolledBack: false, refRollbackReason: null, vsRefRatio: null, vsRefChangePct: null,
    rvol20SameTime: null, vsRefSameTimeRatio: null, historicalProgressF: null, validHistoryDays: 0,
    densityHistoryDays: 0, activeBarRatio: null, lowDensityWarning: false, infoBadge: null };
}
function getHistory(input: ForecastInput, market: EstimatorMarket, rules: MarketSpecialDayCalendar,
  grouped: Map<string, BucketDay>, closed: ReadonlySet<string>) {
  const dates = input.calendar.recentSessions(market, input.day, Number.MAX_SAFE_INTEGER, closed)
    .filter(d => d < input.day).reverse();
  const days: NormalDay[] = [], skipped: string[] = [];
  let ref: NormalDay | null = null, refOpen = true;
  const priorWasQuarantined = market === 'TW' && input.evidence?.untrustedDates?.includes(dates[0]);
  const slots = STANDARD_SLOTS[market];
  let densityDays = 0, positive = 0;
  for (let i = 0; i < dates.length && days.length < WINDOW; i++) {
    const date = dates[i];
    const state = rules.classify(market, date, input.now, grouped.has(date));
    const data = grouped.get(date);
    // A feed can legitimately omit inactive intervals. Measuring density only on fully observed
    // days would make the sparsest names look liquid. Missing or null slots don't add a positive
    // observation, but they are NEVER assigned a fictitious volume for the profile or reference.
    // Ignore entirely absent/conflicted sessions here rather than calling an outage zero trading.
    if (densityDays < WINDOW && data && standardBounds(data, state, slots) && data.values.some(v => v != null)) {
      densityDays++;
      for (const v of data.values) if (v != null && v > 0) positive++;
    }
    const valid = completeNormalDay(date, data, slots, state);
    if (valid) days.push(valid);
    // A quarantined previous TW trading date is an input integrity failure, not evidence
    // authorizing a substitute. Still use earlier valid dates for the independent history profile.
    if (priorWasQuarantined) continue;
    if (ref || i >= MAX_REF_DISTANCE || !refOpen) continue;
    if (state.kind === 'special') {
      skipped.push(date + ' ' + specialDayLabel(state.reason));
    } else if (valid) {
      ref = valid;
    } else if (state.kind === 'normal' && skipped.length) {
      skipped.push(date + ' 無完整有效成交');
    } else {
      // Yesterday was normal but missing/untrusted. Never call an older ticker observation yesterday.
      // Unknown calendar classifications also cannot authorize a substitute reference.
      refOpen = false;
    }
  }
  const history = input.profileCache?.get([market, input.symbol, input.day, input.evidence!.source].join('|'), days, slots)
    ?? buildHistory(days, slots);
  return { history, days, ref, skipped, densityDays, activeBarRatio: densityDays ? positive / (densityDays * slots) : null };
}
function currentPrefix(data: BucketDay | undefined, state: DayClassification, n: number) {
  if (!data) return null;
  const first = Math.max(0, ((state.session?.open ?? data.open) - data.open) / STEP);
  const limit = Math.min(n, state.session ? (state.session.close - data.open) / STEP :
    state.kind === 'special' && state.reason === 'US_HALF_DAY' ? 42 : n);
  if (!Number.isInteger(first) || !Number.isInteger(limit)) return null;
  const end = Math.min(data.values.length, limit);
  if (end <= first) return null;
  let cum = 0;
  for (let i = first; i < end; i++) {
    const v = data.values[i];
    if (v == null || !Number.isSafeInteger(cum += v)) return null;
  }
  return { cum, slot: end - 1, endTime: data.open + end * STEP };
}
function clockText(minutes: number): string {
  return String(Math.floor(minutes / 60)).padStart(2, '0') + ':' + String(minutes % 60).padStart(2, '0');
}

export function forecastVolume(input: ForecastInput): VolumeForecast {
  const { day, symbol, now, evidence: e, options, profileCache } = input;
  const profile = getMarketProfile(symbol), market = profile.market, slots = STANDARD_SLOTS[market];
  const turnover = Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol);
  const output: VolumeForecast = turnover
    ? {...emptyForecast(day), metric:'turnover', unit:'TWD'} : emptyForecast(day);
  const finish = (status: VolumeForecastStatus, statusReason: string): VolumeForecast => ({ ...output, status, statusReason });
  if (!Number.isFinite(now) || now <= 0 || now > 253402300799 || day !== sessionDate(now, profile))
    return finish('unavailable', '交易日期與目前交易所時間不符。');
  const rules = new MarketSpecialDayCalendar(input.calendar, options);
  const sourceOK = !!e && !input.unavailableReason && e.symbol === symbol && e.market === market &&
    (turnover ? market === 'TW' && e.source === 'fugle-index-turnover' && e.metric === 'turnover' && e.unit === 'TWD'
      : e.metric === undefined && e.unit === undefined && e.source === (market === 'TW' ? 'fugle-regular-lots' : 'yahoo-us-rth')) &&
    Number.isFinite(e.asOf) && e.asOf > 0 && Number.isFinite(e.completedThrough) && e.completedThrough > 0;
  if (!sourceOK) profileCache?.clear();
  const closed = new Set(sourceOK ? e.closedSessions : []);
  if (closed.has(day)) return finish('unavailable', '今日休市。');
  const grouped = sourceOK ? groupObserved(e, profile, Math.min(now, e.asOf, e.completedThrough)) : new Map<string, BucketDay>();
  const today = grouped.get(day);
  const state = rules.classify(market, day, now, !!today);
  if (state.kind === 'closed') return finish('unavailable', '今日休市。');
  output.infoBadge = rules.infoBadge(market, day);
  output.source = sourceOK ? e.source : null;
  const current = currentPrefix(today, state, slots);
  if (current) {
    output.currentCumVolume = current.cum;
    output.timeKey = clockText(profile.sessionOpenMinutes + (current.slot + 1) * 5);
    output.delayMinutes = Math.max(0, Math.floor((Math.min(now, state.session?.close ?? today!.open + slots * STEP) - current.endTime) / 60));
  }
  if (state.kind === 'special') return finish('special_day_skipped', state.reason);
  if (!sourceOK) return finish('unavailable', input.unavailableReason || '尚無同一來源、範圍與單位可驗證的正式盤 5 分 K。');
  if (state.kind !== 'normal' || !state.session) return finish('unavailable', '缺少可靠的交易日曆，無法確認基準日或特殊日。');
  const historyIssue = '同一來源的歷史正式盤 5 分 K 暫時無法驗證';
  if (e.historyUnavailable) profileCache?.clear();
  const { history, days, ref, skipped, densityDays, activeBarRatio } = e.historyUnavailable ? {
    history: buildHistory([], slots), days: [], ref: null, skipped: [], densityDays: 0, activeBarRatio: null,
  } : getHistory(input, market, rules, grouped, closed);
  const anchor = market === 'US' && symbol !== '^NDX' ? dailyAnchor(days, ref, e.dailyTotals) : null;
  if (anchor) output.dailyCalibration = {factor: anchor.factor, days: anchor.days};
  output.validHistoryDays = history.validDays;
  output.densityHistoryDays = densityDays;
  output.activeBarRatio = activeBarRatio;
  if (ref) {
    output.refDate = ref.date;
    output.refFullDayVolume = anchor?.refDaily ?? ref.total;
    output.isRefDateRolledBack = skipped.length > 0;
    output.refRollbackReason = skipped.length ? '已跳過 ' + skipped.join('、') : null;
  }
  const config = { ...ESTIMATOR_CONFIG_BY_MARKET[market], ...options?.config };
  const lowDensity = activeBarRatio !== null && activeBarRatio < config.minActiveBarRatio;
  // Share thresholds and the thin-stock warning never apply to an index's turnover.
  const unit = market === 'TW' ? 1000 : 1, minShares = turnover ? 0 : (config.minMedianDailyVolume ?? 0) * unit;
  output.lowDensityWarning = activeBarRatio !== null && activeBarRatio < config.cautionActiveBarRatio ||
    !turnover && history.medianDailyVolume !== null && history.medianDailyVolume < (config.cautionMedianDailyVolume ?? 0) * unit;
  const liquidityReason = history.validDays < MIN_DAYS ? '有效正常歷史不足 15 日（目前 ' + history.validDays + ' 日）。'
    : history.medianDailyVolume === null || history.medianDailyVolume < minShares
      ? '歷史正式盤成交量中位數低於 ' + config.minMedianDailyVolume + (market === 'TW' ? ' 張。' : ' 股。')
      : lowDensity && config.enforceMinActiveBarRatio ? '歷史有效成交密度低於 ' + (config.minActiveBarRatio * 100).toFixed(0) + '%。' : null;
  const haltReason = market === 'TW' ? '報價來源標記暫停交易或漲跌停鎖死。' : '報價來源標記暫停交易（LULD）。';
  const dailyClose = anchor && now >= state.session.close ? e.dailyTotals?.[day] : undefined;
  function publishDaily(volume: number) {
    output.closeVolumeBasis = 'daily';
    compare(volume);
    return finish('post_close', '以當日及基準日已確認的日 K 成交量比較。');
  }
  if (!current) {
    if (validDaily(dailyClose)) return publishDaily(dailyClose);
    if (!turnover && input.haltedOrLocked && now >= state.session.open && now < state.session.close && ref && !e.untrustedDates?.includes(day))
      return liquidityReason ? finish('insufficient_liquidity', liquidityReason) : finish('trading_halted_or_locked', haltReason);
    return finish('unavailable', e.untrustedDates?.includes(day) ? '今日分時成交量待查，暫不估量。' :
      e.historyUnavailable ? historyIssue + '，也尚無可確認的今日累計量。' :
      now >= state.session.close ? '已收盤，尚無可核對的完整正式盤 5 分 K。' :
        now < state.session.open + STEP ? '等待第一根正式盤 5 分 K 完成。' : '今日尚無可驗證的連續已完成 5 分 K，缺漏不補零。');
  }
  if (state.session.open !== today!.open || state.session.close !== today!.open + slots * STEP)
    return finish('unavailable', '交易時段與標準正式盤不一致。');
  const { cum, slot } = current;
  const medianCum = history.medianCumVolume[slot];
  output.historicalProgressF = history.progress[slot] ?? null;
  output.rvol20SameTime = medianCum > 0 ? cum / medianCum : null;
  output.vsRefSameTimeRatio = ref && ref.cum[slot] > 0 ? cum / ref.cum[slot] : null;

  function compare(volume: number) {
    output.estimatedFullDayVolume = volume;
    if (output.refFullDayVolume !== null) {
      output.vsRefRatio = volume / output.refFullDayVolume;
      output.vsRefChangePct = (output.vsRefRatio - 1) * 100;
    }
  }
  if (now >= state.session.close) {
    if (validDaily(dailyClose)) return publishDaily(dailyClose);
    if (slot !== slots - 1 || current.endTime !== state.session.close)
      return finish('unavailable', '已收盤，等待完整正式盤 5 分 K，不以日 K 或未完成量代替。');
    if (anchor) {
      output.closeVolumeBasis = 'estimated';
      compare(cum * anchor.factor);
      return finish('post_close', '當日日 K 成交量尚未確認，以完整分時量校正後估計。');
    }
    compare(cum);
    return finish('post_close', ref ? '正式盤全數完成，顯示實際總量。' :
      '正式盤全數完成；' + (e.historyUnavailable ? historyIssue : '缺少可驗證的基準日') + '，不比較增減。');
  }
  if (e.historyUnavailable) return finish('unavailable', historyIssue + '，只顯示已完成的今日累計量。');
  if (liquidityReason || history.medianDailyVolume === null)
    return finish('insufficient_liquidity', liquidityReason ?? '缺少歷史成交量。');
  if (!turnover && input.haltedOrLocked) return finish('trading_halted_or_locked', haltReason);
  if (!ref) return finish('unavailable', '五個交易日內無可用基準，或前一正常日成交量未驗證。');
  const f = output.historicalProgressF;
  if (f === null) return finish('unavailable', '缺少有效的歷史累計進度。');
  const modelCum = cum * (anchor?.factor ?? 1);
  const estimate = (input.strategy ?? DEFAULT_STRATEGY).estimate({ market, slot, currentCumVolume: modelCum,
    refFullDayVolume: anchor?.refDaily ?? ref.total, medianDailyVolume: anchor?.medianDaily ?? history.medianDailyVolume, historicalProgressF: f, gamma: config.gamma, eta: config.eta });
  if (estimate === null || !Number.isFinite(estimate) || estimate < modelCum || !Number.isFinite(estimate / (anchor?.refDaily ?? ref.total) * 100)) return finish('unavailable', '估量模型無法產生有效結果。');
  compare(estimate);
  return output.timeKey! < config.earlyNoiseBefore || f < 0.08 ? finish('early_noise', '早盤波動大，僅供參考。') : finish('ok', '');
}
