import { reportUrl } from '../report/loadReport';
import { mergeGrowth, parseGrowthFile, parseReportGrowth, type GrowthFile } from './growthData';
export * from './growthData';

export interface GrowthProviderOptions {
  fetcher?: typeof fetch;
  now?: () => number;
  /** Full URL of the file (default: `<base>/us-growth.json`). */
  url?: string;
  /** Parser of the body (default: the US growth file). */
  parse?: (data: unknown) => GrowthFile | null;
}

const RETRY_AFTER_FAILURE_MS = 60_000;
const RELOAD_AFTER_MS = 30 * 60_000;

export class GrowthProvider {
  readonly url: string;
  private readonly parse: (data: unknown) => GrowthFile | null;
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private entry: { at: number; failed: boolean; promise: Promise<GrowthFile | null> } | null = null;
  private lastGood: GrowthFile | null = null;
  get lastLoadFailed(): boolean { return this.entry?.failed ?? false; }

  constructor(base = `${import.meta.env?.BASE_URL ?? '/'}valuation/`, options: GrowthProviderOptions = {}) {
    this.url = options.url ?? `${base.endsWith('/') ? base : `${base}/`}us-growth.json`;
    this.parse = options.parse ?? parseGrowthFile;
    this.fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    this.now = options.now ?? Date.now;
  }

  /** The parsed file, or null when it is not built yet / invalid / offline (and nothing loaded before). */
  load(refresh = false): Promise<GrowthFile | null> {
    const cached = this.entry;
    if (!refresh && cached && this.now() - cached.at < (cached.failed ? RETRY_AFTER_FAILURE_MS : RELOAD_AFTER_MS)) return cached.promise;
    const entry = { at: this.now(), failed: false, promise: Promise.resolve<GrowthFile | null>(null) };
    entry.promise = (async () => {
      try {
        const response = await this.fetcher(this.url, { cache: 'no-cache' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const file = this.parse(JSON.parse(await response.text()));
        if (!file) throw new Error('Invalid growth file');
        this.lastGood = file;
        return file;
      } catch {
        entry.failed = true;
        entry.at = this.now();
        return this.lastGood;
      }
    })();
    this.entry = entry;
    return entry.promise;
  }
}

let defaultProvider: GrowthProvider | null = null;
let reportProvider: GrowthProvider | null = null;
export function growthSourceStatus() { return { reportFailed: reportProvider?.lastLoadFailed ?? false, yahooFailed: defaultProvider?.lastLoadFailed ?? false }; }

/** Shared default instance reading `${BASE_URL}valuation/us-growth.json` (US quarterly, Yahoo). */
export function loadGrowth(refresh = false): Promise<GrowthFile | null> {
  defaultProvider ??= new GrowthProvider();
  return defaultProvider.load(refresh);
}

/** `report/growth.json`, a sibling of latest.json. */
export function reportGrowthUrl(report = reportUrl()): string {
  return new URL('growth.json', report).href;
}

/** Shared instance reading `report/growth.json` (Taiwan and US, quarterly and annual). */
export function loadReportGrowth(refresh = false): Promise<GrowthFile | null> {
  reportProvider ??= new GrowthProvider('', { url: reportGrowthUrl(), parse: parseReportGrowth });
  return reportProvider.load(refresh);
}

/**
 * The growth data for a market: Taiwan = growth.json; US = growth.json merged with us-growth.json (Yahoo).
 * Either source failing only removes its part; null when neither is available.
 */
export async function loadMarketGrowth(market: 'TW' | 'US', refresh = false): Promise<GrowthFile | null> {
  if (market === 'TW') return loadReportGrowth(refresh);
  const [yahoo, financials] = await Promise.all([loadGrowth(refresh), loadReportGrowth(refresh)]);
  return mergeGrowth(yahoo, financials);
}
