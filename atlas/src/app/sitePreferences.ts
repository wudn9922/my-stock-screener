import { bareTaiwanCode, normalizedRecent, type RecentSearch } from './recentSearch';
export type { RecentSearch } from './recentSearch';
import { palette } from './palette';
import { storageName } from './HostingMode';
import { accessState } from '../auth/access';
import { getStorageContextKey, userStorage } from '../auth/storage';

/**
 * Per-device display conveniences for the site shell (not part of the exported workspace):
 * color convention, screener density and recent searches. Storage failures (private mode, blocked storage) fall
 * back to defaults silently.
 */
export type ColorConvention = 'tw' | 'us';
export type ScreenerDensity = 'detail' | 'compact';
export interface SitePreferences {
  screenerDensity?: ScreenerDensity;
  /** `tw`: 紅漲綠跌 (default); `us`: 綠漲紅跌. */
  colors: ColorConvention;
  /** The reader's own choice of dividend-restored charts, by market. Unset follows `restoresDividends`. */
  dividends?: Partial<Record<string, boolean>>;
  recent: RecentSearch[];
}

/** US charts open with dividends restored, as Futu does; Taiwan charts open at traded prices. */
export const restoresDividends = (market: string, choice: SitePreferences['dividends']) => choice?.[market] ?? market === 'US';

const KEY = storageName('atlas-site-preferences');
const defaults: SitePreferences = { colors: 'tw', recent: [] };

function read(): SitePreferences {
  try {
    const raw = userStorage.getItem(KEY);
    if (!raw) return defaults;
    const data = JSON.parse(raw) as Partial<SitePreferences>;
    return {
      colors: data.colors === 'us' ? 'us' : 'tw',
      ...(data.screenerDensity === 'compact' ? { screenerDensity: 'compact' } : {}),
      ...(data.dividends && typeof data.dividends === 'object' ? { dividends: Object.fromEntries(Object.entries(data.dividends).filter(([, on]) => typeof on === 'boolean')) } : {}),
      recent: Array.isArray(data.recent)
        ? normalizedRecent(data.recent.filter(item => !!item && typeof item.symbol === 'string')
            .map(item => ({ symbol: item.symbol, name: typeof item.name === 'string' ? item.name : '' })))
        : [],
    };
  } catch {
    return defaults;
  }
}

let current = read();
let context = getStorageContextKey();
const listeners = new Set<() => void>();

function preferences() {
  const nextContext = getStorageContextKey();
  if (context !== nextContext) {
    context = nextContext;
    current = read();
  }
  return current;
}

accessState.subscribe(() => {
  preferences();
  applyColorConvention(current.colors);
  listeners.forEach((listener) => listener());
});

function write(next: SitePreferences) {
  preferences();
  current = next;
  try {
    userStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    /* Display preferences are optional; keep the in-memory value. */
  }
  applyColorConvention(next.colors);
  listeners.forEach((listener) => listener());
}

export const sitePreferences = {
  /** Re-read after an explicit legacy copy; ordinary startup never reads old keys. */
  refresh() {
    preferences();
    current = read();
    applyColorConvention(current.colors);
    listeners.forEach((listener) => listener());
  },
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
  get: preferences,
  setScreenerDensity(screenerDensity: ScreenerDensity) {
    write({ ...preferences(), screenerDensity });
  },
  setColors(colors: ColorConvention) {
    write({ ...preferences(), colors });
  },
  setDividends(market: string, on: boolean) {
    write({ ...preferences(), dividends: { ...preferences().dividends, [market]: on } });
  },
  addRecent(entry: RecentSearch, directory: readonly RecentSearch[] = []) {
    const previous = preferences();
    const recent = normalizedRecent([entry, ...previous.recent], directory);
    // A numeric launch URL is not a listing. The chart will publish its resolved .TW/.TWO route.
    if (!recent.length || bareTaiwanCode(recent[0]!.symbol)) return;
    if (recent.some((item, i) => item.symbol !== previous.recent[i]?.symbol || item.name !== previous.recent[i]?.name)
      || recent.length !== previous.recent.length) write({ ...previous, recent });
  },
  reconcileRecent(directory: readonly RecentSearch[]) {
    const previous = preferences();
    const recent = normalizedRecent(previous.recent, directory);
    if (recent.length !== previous.recent.length || recent.some((item, i) => item.symbol !== previous.recent[i]!.symbol || item.name !== previous.recent[i]!.name))
      write({ ...previous, recent });
  },
  clearRecent() {
    write({ ...preferences(), recent: [] });
  },
};

export interface UpDownColors {
  up: string;
  down: string;
}
/** Candle/volume colors; also mirrored as CSS variables `--up` / `--down`. */
export function upDownColors(colors: ColorConvention = current.colors): UpDownColors {
  return colors === 'tw' ? { up: palette.red, down: palette.green } : { up: palette.green, down: palette.red };
}

export function applyColorConvention(colors: ColorConvention = current.colors) {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.colors = colors;
}
