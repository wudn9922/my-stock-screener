import { userStorage } from '../auth/storage';
import { FILTER_PARAM_PATTERN } from './screenerFilters/codec';

// Public filter API for pages, saved strategies, routing and exports.
export {
  type FilterRange, type GrowthGate, type YearGate, type FundamentalKind, type ExtraGrowthGate,
  type AccelPeriod, MAX_GATE_QUARTERS, MAX_GATE_YEARS, QUARTER_PRESETS, YEAR_PRESETS,
  MAX_STREAK_YEARS, GROWTH_PRESETS, isCustomGrowthMin, SHARE_DEFAULT, SHARE_PRESETS, enoughPeriods,
  TREND_FLAGS, type TrendFlag, TREND_LABELS, NEAR20_RANGE, type FilterState, VOLATILITY_FILTERS,
  VOLATILITY_EDITOR_BOUNDS, EMPTY_FILTERS, VOLUME_PRESETS, SHARE_VOLUME_PRESETS, AMOUNT_PRESETS,
  CAP_PRESETS, formatCap, amountUnit, amountThresholdOf, formatAmount, qualityLabel, recentExcludedEps, volumeThresholdOf,
  formatShares, toggleVolume, isCustomVolume, AMBUSH_PRESET_LABEL, AMBUSH_MIN_VOLUME_TW,
  AMBUSH_MIN_TURNOVER_US, ambushPreset, dailyLatentPreset, ambushLiquidityUnavailable, type FixedScreenerMa,
  type FixedScreenerMas, type FilterKey, FILTER_KEYS, type TrendMaKey, type FilterContext,
  type FilterAvailability, needsMonthlyRevenue, needsGrowth,
} from './screenerFilters/state';
export * from './screenerFilters/codec';
export * from './screenerFilters/values';
export * from './screenerFilters/availability';
export * from './screenerFilters/evaluate';
export * from './screenerFilters/chips';

// --------------------------------------------------------------- storage

/** Legacy per-market conditions, retained for settings import/export compatibility. */
export const FILTER_STORAGE_KEY = 'atlas-screener-filters-v1';

type FilterStorage = Pick<Storage, 'getItem' | 'setItem'>;
function storage(): FilterStorage {
  return userStorage;
}

/** Stored `f` text for a market; null when nothing was saved (or storage is unavailable). */
export function readStoredFilters(market: 'TW' | 'US', store: FilterStorage | null = storage()): string | null {
  try {
    const raw = store?.getItem(FILTER_STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    const value = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>)[market] : undefined;
    return typeof value === 'string' && (value === '' || FILTER_PARAM_PATTERN.test(value)) ? value : null;
  } catch {
    return null;
  }
}

export function writeStoredFilters(market: 'TW' | 'US', text: string, store: FilterStorage | null = storage()): void {
  try {
    if (!store) return;
    let record: Record<string, unknown> = {};
    try {
      const parsed: unknown = JSON.parse(store.getItem(FILTER_STORAGE_KEY) ?? '{}');
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) record = parsed as Record<string, unknown>;
    } catch {
      // A corrupt entry is replaced.
    }
    store.setItem(FILTER_STORAGE_KEY, JSON.stringify({ ...record, [market]: text }));
  } catch {
    // Private mode / quota: the URL still carries the conditions.
  }
}
