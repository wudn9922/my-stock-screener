import type { GroupItem, MetricMa } from '../../report/schema';
import { maDistance, maValue } from '../../ui/format';
import { growthKey, type GrowthFile, type GrowthRecord } from '../../fundamentals/GrowthProvider';
import {
  MAX_STREAK_YEARS, SHARE_DEFAULT, enoughPeriods, type AccelPeriod, type FixedScreenerMas, type FundamentalKind,
} from './state';

/** Close vs SMA distance in %: the report metrics first, then the group's own MA values. */
export function maDeviation(item: GroupItem, period: MetricMa): number | null {
  return item.metrics?.ma[`${period}`] ?? maDistance(item.close, maValue(item.maValues, period));
}

export function screenerMa(item: GroupItem, fixed?: FixedScreenerMas): { label: string; distance: number | null } {
  const reference = fixed?.[item.symbol];
  return reference
    ? { label: `MA${reference.period}`, distance: reference.distance }
    : { label: 'EMA20', distance: item.metrics?.ema20 ?? null };
}

export function growthRecordFor(item: GroupItem, growth: GrowthFile | null | undefined): GrowthRecord | null {
  return growth?.items.get(growthKey(item.symbol)) ?? null;
}

/** Per period of a gate: growth, decline, or missing (no number and no counted turnaround). */
export interface GateTally {
  growth: number;
  decline: number;
  missing: number;
  /** Periods with data: growth + decline (the share's denominator). */
  measured: number;
}

/**
 * The latest `periods` values (index 0 = latest) sorted into growth (YoY ≥ min), decline (YoY < min) and missing.
 * `turns` flags the periods that turned from a loss to a profit (their YoY is undefined): with `includeTurn`
 * (含虧轉盈) such a period is growth, without it a decline. A period with no number and no turnaround is missing.
 */
export function gateTally(
  values: readonly (number | null)[] | undefined,
  periods: number,
  min: number,
  turns: readonly boolean[] = [],
  includeTurn = true,
): GateTally {
  let growth = 0;
  let decline = 0;
  let missing = 0;
  for (let slot = 0; slot < periods; slot++) {
    const value = values?.[slot] ?? null;
    if (value === null) {
      if (!turns[slot]) missing += 1;
      else if (includeTurn) growth += 1;
      else decline += 1;
    } else if (value >= min) growth += 1;
    else decline += 1;
  }
  return { growth, decline, missing, measured: growth + decline };
}

/**
 * A gate over the latest `gate.quarters` / `gate.years` periods: growth periods ÷ periods with data ≥ the share P
 * (missing periods are left out of the count). Fewer than ceil(N/2) periods with data is 「資料不足」: the stock is
 * kept only with `keepMissing`. P = 100 with no missing period is the old rule: every period grows.
 */
export function growthGatePasses(
  values: readonly (number | null)[] | undefined,
  gate: { min: number; share?: number } & ({ quarters: number } | { years: number }),
  keepMissing: boolean,
  turns: readonly boolean[] = [],
  includeTurn = true,
): boolean {
  const periods = 'years' in gate ? gate.years : gate.quarters;
  const { growth, measured } = gateTally(values, periods, gate.min, turns, includeTurn);
  if (measured < enoughPeriods(periods)) return keepMissing;
  return growth * 100 >= (gate.share ?? SHARE_DEFAULT) * measured;
}

/** Compare consecutive YoY rates of the chosen period; never substitute quarterly data for annual data. */
export function epsAccelStatus(record: GrowthRecord | null, includeTurn: boolean, period: AccelPeriod = 'quarterly'): 'yes' | 'no' | 'unknown' {
  if (!record) return 'unknown';
  const values = period === 'annual' ? record.epsYoYAnnual : record.epsYoY;
  const turns = period === 'annual' ? record.epsTurnAnnual : record.epsTurnQ;
  const latest = values[0] ?? null;
  const previous = values[1] ?? null;
  const latestTurn = includeTurn && (turns[0] ?? false);
  if (latest !== null && previous !== null) return latest > previous ? 'yes' : 'no';
  // Turned to a profit after a period with a numeric YoY: preserve the existing turnaround rule.
  if (latestTurn && previous !== null) return 'yes';
  // The previous period was a turnaround (no numeric rate to beat).
  if (latest !== null && includeTurn && (turns[1] ?? false)) return 'no';
  return 'unknown';
}

/**
 * EPS growth streak: how many fiscal years in a row, counting back from the latest one (index 0), have an annual
 * EPS YoY above 0; a loss-to-profit turn counts as growth when `includeTurn`. The count stops at the first year that
 * does not grow, and never passes the stored horizon (10 years). `stop` says why: 'decline' = a year with YoY ≤ 0,
 * 'missing' = no number (no year-ago EPS base, a gap in the years, or a turn while turns do not count), null when
 * every stored year grew.
 */
export function epsStreak(
  record: GrowthRecord | null | undefined,
  includeTurn: boolean,
): { years: number; stop: 'decline' | 'missing' | null } {
  const values = record?.epsYoYAnnual ?? [];
  const turns = record?.epsTurnAnnual ?? [];
  for (let slot = 0; slot < MAX_STREAK_YEARS; slot++) {
    const value = values[slot] ?? null;
    if (value === null) {
      if (includeTurn && turns[slot]) continue;
      return { years: slot, stop: 'missing' };
    }
    if (value <= 0) return { years: slot, stop: 'decline' };
  }
  return { years: MAX_STREAK_YEARS, stop: null };
}

/**
 * `epss:N`: the streak is at least N years. A streak that stops at missing data before N years is kept only with
 * `keepMissing` (the same rule as the YoY gates); a year of decline always excludes the stock.
 */
export function streakPasses(record: GrowthRecord | null | undefined, years: number, keepMissing: boolean, includeTurn: boolean): boolean {
  const streak = epsStreak(record, includeTurn);
  return streak.years >= years || (keepMissing && streak.stop === 'missing');
}

/** How many of the rows have enough periods with data (ceil(N/2) of the latest N; a turnaround counts when allowed) for the gate to judge them. */
export function gateCoverage(
  items: readonly GroupItem[],
  growth: GrowthFile | null | undefined,
  kind: FundamentalKind,
  periods: number,
  includeTurn: boolean,
): number {
  let covered = 0;
  for (const item of items) {
    const record = growthRecordFor(item, growth);
    if (!record) continue;
    const values = kind === 'eps' ? record.epsYoY : kind === 'rev' ? record.revYoY : kind === 'epsY' ? record.epsYoYAnnual : record.revYoYAnnual;
    const turns = kind === 'eps' ? record.epsTurnQ : kind === 'epsY' ? record.epsTurnAnnual : [];
    if (gateTally(values, periods, -Infinity, turns, includeTurn).measured >= enoughPeriods(periods)) covered += 1;
  }
  return covered;
}

/**
 * How many rows have all of the latest `years` annual EPS values (a turnaround when it counts): the data a streak of
 * `years` can be judged on at all. Rows with a gap in those years cannot show such a streak.
 */
export function streakCoverage(items: readonly GroupItem[], growth: GrowthFile | null | undefined, years: number, includeTurn: boolean): number {
  let covered = 0;
  for (const item of items) {
    const record = growthRecordFor(item, growth);
    if (!record) continue;
    const { measured } = gateTally(record.epsYoYAnnual, years, -Infinity, includeTurn ? record.epsTurnAnnual : [], true);
    if (measured === years) covered += 1;
  }
  return covered;
}

/** How many rows have comparable YoY values for the chosen acceleration period. */
export function accelCoverage(items: readonly GroupItem[], growth: GrowthFile | null | undefined, includeTurn: boolean, period: AccelPeriod = 'quarterly'): number {
  let covered = 0;
  for (const item of items) if (epsAccelStatus(growthRecordFor(item, growth), includeTurn, period) !== 'unknown') covered += 1;
  return covered;
}
