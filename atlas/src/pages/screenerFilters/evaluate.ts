import { matchingPatterns } from '../../report/chartPatterns';
import { foreignSteadyStatus } from '../../report/foreignRanking';
import { insiderConditionStatus } from '../../report/insiderBuys';
import { monthlyYoYs } from '../../report/monthlyRevenue';
import type { GroupItem } from '../../report/schema';
import { screenerPeValue } from '../../fundamentals/peFigures';
import { peRiverPercentile } from '../../fundamentals/peRiverRank';
import { filterAvailability, growthQualityAvailability, growthSourceFields, trendFlagUnavailable } from './availability';
import {
  NEAR20_RANGE, VOLATILITY_FILTERS, ambushLiquidityUnavailable, needsGrowth, recentExcludedEps, volatilityValue,
  type FilterContext, type FilterRange, type FilterState, type TrendFlag,
} from './state';
import { epsAccelStatus, growthGatePasses, growthRecordFor, maDeviation, screenerMa, streakPasses } from './values';

const inRange = (value: number | null, range: FilterRange) =>
  value !== null && (range.min === null || value >= range.min) && (range.max === null || value <= range.max);

const TREND_TESTS: Record<TrendFlag, (item: GroupItem) => boolean> = {
  a20: (item) => (maDeviation(item, 20) ?? 0) > 0,
  a50: (item) => (maDeviation(item, 50) ?? 0) > 0,
  a200: (item) => (maDeviation(item, 200) ?? 0) > 0,
  near20: (item) => {
    const distance = maDeviation(item, 20);
    // The epsilon only absorbs float noise of distances derived from the group's MA values.
    return distance !== null && distance >= NEAR20_RANGE.min - 1e-9 && distance <= NEAR20_RANGE.max + 1e-9;
  },
  slope: (item) => (item.metrics?.ma20Slope5 ?? 0) > 0,
  stack: (item) => {
    const d20 = maDeviation(item, 20),
      d50 = maDeviation(item, 50),
      d200 = maDeviation(item, 200);
    return d20 !== null && d50 !== null && d200 !== null && 0 < d20 && d20 < d50 && d50 < d200;
  },
  // An exclusion: only a known downtrend is removed.
  nobear: (item) => item.metrics?.trend !== 'down',
};

/**
 * Rows that pass every usable condition (see `filterAvailability`). A stock missing the value a
 * condition needs is excluded; fundamentals follow `keepMissing`. A valid growth or Taiwan
 * monthly source must evaluate missing values per stock even if this group has no comparisons.
 * Watchlist baseline protection still uses `filterAvailability` before calling this evaluator.
 */
export function applyFilters(items: readonly GroupItem[], state: FilterState, context: FilterContext): GroupItem[] {
  const dateSensitive = state.dayVol != null || state.vol !== null || state.vr !== null
    || (state.amt != null && items.some(item => item.metrics?.turnover20 != null))
    || state.rs !== null || state.rs1 !== null || state.rs3 !== null;
  const observationDay = state.dayVol != null ? (context.dailyAsOf ?? context.asOf) : context.asOf;
  if (observationDay && dateSensitive) items = items.filter(item => item.asOf === observationDay);
  const available = filterAvailability(items, context);
  if (state.dayVol != null && (!observationDay || available.dayVol
    || state.tr.some(flag => trendFlagUnavailable(flag, available)))) return [];
  // Old standalone turnover filters deliberately leave an entirely unavailable field unapplied.
  // The reconstructed v2 preset (including a shared URL) may never admit a stock on that basis.
  if (ambushLiquidityUnavailable(state, context.market, available)) return [];
  // Source absence, a wrong-market file, or an absent metric *field* cannot be
  // reinterpreted as per-stock missing data (not even with nd:keep). The caller
  // must surface an unverified-source status instead of exporting these rows.
  if (needsGrowth(state)) {
    if (!context.growth || (context.growth.market && context.growth.market !== context.market)) return [];
    const fields = growthSourceFields(context.growth, context.market);
    // An entirely disjoint group cannot establish that this source covers any of its stocks.
    // This is different from matching records whose individual YoY slots are all null.
    if (!items.some(item => growthRecordFor(item, context.growth) !== null)) return [];
    if ((state.eps && !fields.eps) || (state.rev && !fields.rev) ||
      (state.epsY && !fields.epsY) || (state.revY && !fields.revY) ||
      (state.epss !== null && !fields.epss) || (state.accel && !fields.accel) ||
      (state.accelY && !fields.accelY) ||
      (state.extraGates ?? []).some(({ kind }) => !fields[kind])) return [];
    if (state.fq || state.fqeps) {
      const quality = growthQualityAvailability(items, context);
      if ((state.fq && quality.fq) || (state.fqeps && quality.fqeps)) return [];
    }
  }
  const tests: ((item: GroupItem) => boolean)[] = [];
  const ema20 = state.ema20;
  if (ema20 && !available.ema20) tests.push((item) => inRange(screenerMa(item, context.fixedMAs).distance, ema20));
  for (const flag of state.tr) if (!trendFlagUnavailable(flag, available)) tests.push(TREND_TESTS[flag]);
  const { hi, rs, rs3, rs1, vr, vol, eps, rev, epsY, revY, epss, accel, turn, keepMissing } = state;
  if (hi !== null && !available.hi) tests.push((item) => (item.metrics?.fromHi52 ?? -Infinity) >= -hi);
  if (rs !== null && !available.rs) tests.push((item) => (item.metrics?.rsRank ?? -Infinity) >= rs);
  if (rs3 !== null && !available.rs3) tests.push((item) => (item.metrics?.rs63 ?? -Infinity) > rs3);
  if (rs1 !== null && !available.rs1) tests.push((item) => (item.metrics?.rs21 ?? -Infinity) > rs1);
  if (vr !== null && !available.vr) tests.push((item) => (item.metrics?.volVsPrev ?? -Infinity) >= vr);
  if (state.dayVol != null) tests.push(item => item.status !== 'failed' && (item.volume ?? -Infinity) >= state.dayVol!);
  if (vol !== null && !available.vol) tests.push((item) => (item.metrics?.volumeAvg20 ?? -Infinity) >= vol);
  for (const filter of VOLATILITY_FILTERS) {
    const bound = state[filter.key];
    if (bound != null && !available[filter.key])
      tests.push(item => (volatilityValue(item, filter) ?? Infinity) <= bound);
  }
  // An unavailable P/E source must never turn an applied numeric condition into an unfiltered list.
  if (state.excludeHighNonOp) {
    if (!context.pe) return [];
    tests.push(item => !context.pe?.[item.symbol]?.profitQuality?.nonOp);
  }
  if (state.pe) tests.push(item => item.status !== 'failed' && inRange(screenerPeValue(context.pe?.[item.symbol]), state.pe!));
  // Same rule as P/E: a missing river file or a stock without a current river position is excluded, never kept.
  if (state.per) tests.push(item => item.status !== 'failed' && inRange(peRiverPercentile(context.peRiver, item.symbol), state.per!));
  if (state.amt != null && !available.amt) tests.push(item => (item.metrics?.turnover20 ?? -Infinity) >= state.amt!);
  if (state.cap != null && !available.cap) tests.push(item => (item.profile?.marketCap ?? -Infinity) >= state.cap!);
  const record = (item: GroupItem) => growthRecordFor(item, context.growth);
  if (state.fq) tests.push(item => {
    const quality = record(item)?.quality;
    return quality == null || (state.fq === 'good' ? quality === 'good' : quality !== 'limited');
  });
  const insider = state.insider;
  if (insider) tests.push(item => context.market === 'US' && item.status !== 'failed' && insiderConditionStatus(context.insiderBuys, item, insider) === true);
  if (state.fbuy) tests.push(item => context.market === 'TW' && item.status !== 'failed' && foreignSteadyStatus(context.foreignRanking, item, state.fbuy || undefined) === true);
  if (state.kp) {
    const kp = state.kp;
    tests.push(item => item.status !== 'failed' && matchingPatterns(context.chartPatterns, context.market, item.symbol, kp).length > 0);
  }
  if (state.fqeps) tests.push(item => recentExcludedEps(record(item)) === 0);
  if (eps && context.growth)
    tests.push((item) => {
      const r = record(item);
      return growthGatePasses(r?.epsYoY, eps, keepMissing, r?.epsTurnQ ?? [], turn);
    });
  if (epsY && context.growth)
    tests.push((item) => {
      const r = record(item);
      return growthGatePasses(r?.epsYoYAnnual, epsY, keepMissing, r?.epsTurnAnnual ?? [], turn);
    });
  if (epss !== null && context.growth) tests.push((item) => streakPasses(record(item), epss, keepMissing, turn));
  if (state.mrev && context.market === 'TW' && context.monthlyRevenue) {
    const gate = state.mrev;
    tests.push(item => growthGatePasses(monthlyYoYs(context.monthlyRevenue, item.symbol, gate.months), { quarters: gate.months, min: gate.min }, keepMissing));
  }
  if (state.mrev3 != null && context.market === 'TW' && context.monthlyRevenue) {
    const min = state.mrev3;
    tests.push(item => { const value = context.monthlyRevenue?.items[item.symbol]?.yoy3; return value == null ? keepMissing : value >= min; });
  }
  if (rev && context.growth) tests.push((item) => growthGatePasses(record(item)?.revYoY, rev, keepMissing));
  if (revY && context.growth) tests.push((item) => growthGatePasses(record(item)?.revYoYAnnual, revY, keepMissing));
  if (accel && context.growth)
    tests.push((item) => {
      const status = epsAccelStatus(record(item), turn);
      return status === 'yes' || (status === 'unknown' && keepMissing);
    });
  if (state.accelY && context.growth)
    tests.push((item) => {
      const status = epsAccelStatus(record(item), turn, 'annual');
      return status === 'yes' || (status === 'unknown' && keepMissing);
    });
  for (const { kind, gate } of state.extraGates ?? []) {
    if (!context.growth) continue;
    tests.push((item) => {
      const r = record(item);
      const values = kind === 'eps' ? r?.epsYoY : kind === 'epsY' ? r?.epsYoYAnnual : kind === 'rev' ? r?.revYoY : r?.revYoYAnnual;
      const turns = kind === 'eps' ? r?.epsTurnQ : kind === 'epsY' ? r?.epsTurnAnnual : [];
      return growthGatePasses(values, gate, keepMissing, turns ?? [], turn);
    });
  }
  return tests.length ? items.filter((item) => tests.every((test) => test(item))) : [...items];
}
