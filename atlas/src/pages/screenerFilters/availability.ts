import { canFilterForeignSteady } from '../../report/foreignRanking';
import { canFilterInsiderBuys } from '../../report/insiderBuys';
import { monthlyYoYs } from '../../report/monthlyRevenue';
import type { GroupItem } from '../../report/schema';
import type { GrowthFile, GrowthRecord } from '../../fundamentals/GrowthProvider';
import { peRiverPercentile } from '../../fundamentals/peRiverRank';
import {
  VOLATILITY_FILTERS, recentExcludedEps, volatilityValue,
  type FilterAvailability, type FilterContext, type FilterState, type TrendFlag, type VolatilityKey,
} from './state';
import { growthRecordFor, maDeviation, screenerMa } from './values';

export const NO_METRICS_REASON = '此群組的每日報告尚未包含這項指標（新版報告產生後提供）';
export const NO_GROWTH_REASON = '基本面資料（財報成長）尚未產生或暫時無法取得。';
export const NO_GROWTH_ROWS_REASON = '這個群組的股票沒有這項基本面資料。';

/** Source-wide field coverage, not whether this group's stocks have a comparable number.
 * An all-null array means the field exists and per-stock keepMissing rules still apply;
 * Yahoo-only US growth has no annual arrays and cannot verify annual conditions at all.
 */
export const GROWTH_NUMERIC_KEYS = ['eps', 'rev', 'epsY', 'revY', 'epss', 'accel', 'accelY'] as const;
export const GROWTH_SOURCE_KEYS = [...GROWTH_NUMERIC_KEYS, 'fq', 'fqeps'] as const;
export function growthSourceFields(growth: GrowthFile, market: 'TW' | 'US'): Record<(typeof GROWTH_NUMERIC_KEYS)[number], boolean> {
  // A Yahoo-only US document is not evidence for Taiwan, even if it contains valid YoY arrays.
  const records = growth.market && growth.market !== market ? [] : [...growth.items.values()];
  const epsQ = records.some(record => record.epsYoY.length > 0 || record.epsTurnQ.some(Boolean));
  const revQ = records.some(record => record.revYoY.length > 0);
  const epsY = records.some(record => record.epsYoYAnnual.length > 0 || record.epsTurnAnnual.some(Boolean));
  const revY = records.some(record => record.revYoYAnnual.length > 0);
  return { eps: epsQ, rev: revQ, epsY, revY, epss: epsY, accel: epsQ, accelY: epsY };
}

/**
 * Quality gates are exclusions, not numeric growth thresholds. A group with matching
 * records but unknown individual quality can still use a same-market quality source.
 * Saved watchlists deliberately retain the stricter group-wide filterAvailability check.
 */
export function growthQualityAvailability(items: readonly GroupItem[], context: FilterContext): Pick<FilterAvailability, 'fq' | 'fqeps'> {
  const { growth, market } = context;
  const unavailable = (reason: string) => ({ fq: reason, fqeps: reason });
  if (context.growthLoading || growth === undefined) return unavailable('基本面資料載入中…');
  if (!growth || (growth.market && growth.market !== market)) return unavailable(NO_GROWTH_REASON);
  if (!items.some(item => growthRecordFor(item, growth) !== null)) return unavailable(NO_GROWTH_ROWS_REASON);
  let hasQuality = false;
  let hasExclusions = false;
  for (const [symbol, record] of growth.items) {
    // growth.json contains both markets; its Taiwan keys use the normalized -TW/-TWO suffix.
    const recordMarket = /^\d{4,6}[A-Z]?-(?:TW|TWO)$/.test(symbol) ? 'TW' : 'US';
    if (!growth.market && recordMarket !== market) continue;
    if (record.quality !== null) {
      hasQuality = true;
      hasExclusions = true;
      break;
    }
    if (recentExcludedEps(record) !== 0) hasExclusions = true;
  }
  return {
    fq: hasQuality ? null : NO_GROWTH_ROWS_REASON,
    fqeps: hasExclusions ? null : NO_GROWTH_ROWS_REASON,
  };
}

export function filterAvailability(items: readonly GroupItem[], context: FilterContext): FilterAvailability {
  const any = (value: (item: GroupItem) => number | null | undefined) => items.some((item) => {
    const v = value(item);
    return v !== null && v !== undefined;
  });
  const reason = (ok: boolean) => (ok ? null : NO_METRICS_REASON);
  // Fundamentals: the data must be loaded and some row must have the specific number.
  const fundamentals = (has: (record: GrowthRecord) => boolean): string | null => {
    if (context.growthLoading || context.growth === undefined) return '基本面資料載入中…';
    if (context.growth === null || (context.growth.market && context.growth.market !== context.market)) return NO_GROWTH_REASON;
    return items.some((item) => {
      const record = growthRecordFor(item, context.growth);
      return record !== null && has(record);
    })
      ? null
      : NO_GROWTH_ROWS_REASON;
  };
  const someNumber = (values: readonly (number | null)[], turns: readonly boolean[] = []) =>
    values.some((value) => value !== null) || turns.some(Boolean);
  return {
    chg: items.some((item) => item.changePct !== null) ? null : '此群組沒有漲跌資料',
    ema20: context.maReferenceReason ?? reason(any((item) => screenerMa(item, context.fixedMAs).distance)),
    ma20: reason(any((item) => maDeviation(item, 20))),
    ma50: reason(any((item) => maDeviation(item, 50))),
    ma200: reason(any((item) => maDeviation(item, 200))),
    tr: reason(items.some((item) => item.metrics)),
    hi: reason(any((item) => item.metrics?.fromHi52)),
    rs: reason(any((item) => item.metrics?.rsRank)),
    rs3: reason(any((item) => item.metrics?.rs63)),
    rs1: reason(any((item) => item.metrics?.rs21)),
    vr: reason(any((item) => item.metrics?.volVsPrev)),
    vol: any((item) => item.metrics?.volumeAvg20) ? null : '此群組沒有近 20 日平均成交量資料（需完整 20 個交易日）',
    dayVol: (context.dailyAsOf ?? context.asOf) && items.some(item => item.asOf === (context.dailyAsOf ?? context.asOf) && item.volume != null && item.status !== 'failed')
      ? null : '此群組沒有同一資料日的完整日 K 成交量',
    amt: any((item) => item.metrics?.turnover20) ? null : '此群組沒有完整 20 日平均成交金額資料',
    cap: any((item) => item.profile?.marketCap) ? null : '此群組沒有市值資料，請改用全市場',
    fq: fundamentals(record => record.quality !== null),
    fqeps: fundamentals(record => record.quality !== null || recentExcludedEps(record) !== 0),
    ...(Object.fromEntries(VOLATILITY_FILTERS.map(filter => [
      filter.key, reason(any(item => volatilityValue(item, filter))),
    ])) as Record<VolatilityKey, string | null>),
    pe: context.pe === undefined ? '本益比資料載入中…' : context.pe === null ? '本益比資料尚未產生或暫時無法取得' : null,
    per: context.peRiver === undefined
      ? '本益比河流資料載入中…'
      : context.peRiver === null
        ? '本益比河流資料尚未產生或暫時無法取得'
        : items.some((item) => peRiverPercentile(context.peRiver, item.symbol) !== null)
          ? null
          : '這個群組的股票沒有可用的本益比河流',
    eps: fundamentals((record) => someNumber(record.epsYoY, record.epsTurnQ)),
    rev: fundamentals((record) => someNumber(record.revYoY)),
    insider: insiderBuysUnavailable(context),
    fbuy: foreignSteadyUnavailable(context)
      ?? (any((item) => item.metrics?.turnover20) ? null : '此群組沒有完整 20 日平均成交金額資料'),
    kp: chartPatternsUnavailable(context),
    mrev: context.market !== 'TW' ? '美股不適用' : context.monthlyRevenue === undefined ? '月營收資料載入中…' : !context.monthlyRevenue ? '月營收資料尚未產生或暫時無法取得' : items.some(item => monthlyYoYs(context.monthlyRevenue, item.symbol, 12).some(v => v !== null)) ? null : '此群組沒有可用月營收年增率',
    mrev3: context.market !== 'TW' ? '美股不適用' : context.monthlyRevenue === undefined ? '月營收資料載入中…' : !context.monthlyRevenue ? '月營收資料尚未產生或暫時無法取得' : items.some(item => context.monthlyRevenue?.items[item.symbol]?.yoy3 != null) ? null : '此群組沒有可用近三月累計營收年增率',
    epsY: fundamentals((record) => someNumber(record.epsYoYAnnual, record.epsTurnAnnual)),
    revY: fundamentals((record) => someNumber(record.revYoYAnnual)),
    epss: fundamentals((record) => someNumber(record.epsYoYAnnual, record.epsTurnAnnual)),
    accel: fundamentals((record) => record.epsYoY.length > 1 || record.epsTurnQ[0] === true),
    accelY: fundamentals((record) => record.epsYoYAnnual.some((value) => value !== null) || record.epsTurnAnnual.some(Boolean)),
  };
}

/** Trend flags reuse the MA distances, so most work on report rows without metrics too. */
export function trendFlagUnavailable(flag: TrendFlag, availability: FilterAvailability): string | null {
  if (flag === 'a20' || flag === 'near20') return availability.ma20;
  if (flag === 'a50') return availability.ma50;
  if (flag === 'a200') return availability.ma200;
  if (flag === 'stack') return availability.ma20 ?? availability.ma50 ?? availability.ma200;
  return availability.tr;
}

/** Only the full-market list carries market values and half-year returns; elsewhere the small-company condition would wrongly find nothing. */
export function insiderMarketCapUnavailable(insider: FilterState['insider'], items: readonly GroupItem[]): string | null {
  return insider === 'small' && items.length > 0 && !items.some(item => item.profile?.marketCap != null && item.metrics?.r126 != null)
    ? '這份名單沒有市值或近半年漲跌資料，請改用美股全市場' : null;
}

export function insiderBuysUnavailable(context: Pick<FilterContext, 'market' | 'insiderBuys'>): string | null {
  if (context.market !== 'US') return '內部人買進條件僅適用美股';
  if (context.insiderBuys === undefined) return '內部人買進資料載入中…';
  if (!context.insiderBuys) return 'SEC 內部人買進資料尚未產生或暫時無法取得';
  if (canFilterInsiderBuys(context.insiderBuys)) return null;
  const reason = context.insiderBuys.filterCoverage?.reason;
  if (reason === 'index-gap') return 'SEC 每日申報索引尚有缺日，暫停內部人買進篩選';
  if (reason === 'filing-limit') return 'SEC 未核實申報過多，暫停內部人買進篩選';
  return 'SEC 內部人申報尚未齊備，暫停內部人買進篩選';
}

export function foreignSteadyUnavailable(context: Pick<FilterContext, 'market' | 'foreignRanking'>): string | null {
  if (context.market !== 'TW') return '外資買進條件僅適用台股';
  if (context.foreignRanking === undefined) return '外資持股資料載入中…';
  if (!context.foreignRanking) return '外資持股資料尚未產生或暫時無法取得';
  return canFilterForeignSteady(context.foreignRanking) ? null : '外資持股紀錄還不滿 13 週';
}

export function chartPatternsUnavailable(context: Pick<FilterContext, 'market' | 'chartPatterns'>): string | null {
  if (context.chartPatterns === undefined) return 'K 線型態資料載入中…';
  return context.chartPatterns?.[context.market] ? null : 'K 線型態資料尚未產生或暫時無法取得';
}
