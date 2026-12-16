/** Public, read-only archive. CSVs use the existing disposable market IndexedDB cache. */
import archiveInstruments from '../../../config/kline-archive-instruments.json';
import { CachedMarketDataProvider, type CachedMarketDataOptions } from './CachedMarketDataProvider';
import { usableBarResult } from './KlineIntegrity';
import { calendarDate, getMarketProfile, marketDateTime } from './MarketProfile';
import { normalizeSymbol, type Bar, type BarResult, type MarketRange, type Quote } from './MarketDataProvider';
import { closedMarketDates, loadMarketClosures, withoutClosedDates } from './MarketClosures';
import { adjustTwArchiveBars, loadTwArchiveSplits } from './TwArchiveSplits';

export const ARCHIVE_BASE = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
export const ARCHIVE_SOURCE = 'GitHub 永久封存';
const PARTIAL_ARCHIVE = ' · 部分年度暫時無法讀取';
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const DAY = 86400;
const ADVANCE_RECHECK_MS = 5 * 60_000;
class ArchiveYearHashError extends Error {}

export const archiveSource = (incomplete?: boolean) => ARCHIVE_SOURCE + (incomplete ? PARTIAL_ARCHIVE : '');
// The publisher assigns the international index instruments to a distinct bucket.
const globalIndices = new Set(archiveInstruments.indices.filter(index => index.bucket === 'global').map(index => index.symbol));
export const isGlobalArchivedIndex = (symbol: string) => globalIndices.has(normalizeSymbol(symbol));

type ArchiveBucket = 'tw' | 'us' | 'global';
function archiveBucket(symbol: string): ArchiveBucket {
  return globalIndices.has(symbol) ? 'global' : getMarketProfile(symbol).market === 'TW' ? 'tw' : 'us';
}

export interface ArchiveEntry {
  version: 1; symbol: string; market: ArchiveBucket; path: string; firstDate: string; lastDate: string;
  years: Record<string, { sha256: string; firstDate: string; lastDate: string; rows: number; csvBytes: number }>;
}
export interface ArchiveOptions {
  baseUrl?: string; fetcher?: typeof fetch; now?: () => number;
  cache?: false | CachedMarketDataOptions;
  timeoutMs?: number;
  /** Request owner; shared downloads belong to the document, not an individual chart. */
  page?: Pick<Window, 'addEventListener' | 'removeEventListener'>;
}

export function parseArchiveCsv(text: string, symbol: string, year: number): BarResult {
  const lines = text.trim().split(/\r?\n/);
  if (lines.shift() !== 'Date,Open,High,Low,Close,Volume') throw new Error('封存 CSV 欄位不符');
  const missingVolumeAt: number[] = [];
  const bars: Bar[] = [];
  let previous = '';
  for (const line of lines) {
    const values = line.split(',');
    const date = values[0]!;
    const bucket = Date.parse(date + 'T00:00:00Z') / 1000;
    if (values.length !== 6 || !DATE.test(date) || !Number.isFinite(bucket)
      || new Date(bucket * 1000).toISOString().slice(0, 10) !== date || !date.startsWith(`${year}-`) || date <= previous)
      throw new Error('封存 CSV 日期或排序不符');
    previous = date;
    // Preserve the existing stock/Yahoo daily anchor convention; TPEx's official
    // ^TWOII series uses a UTC date key. The global comparison also consumes
    // venue trading dates as date keys, never New York session-open timestamps.
    const profile = getMarketProfile(symbol);
    const time = symbol === '^TWOII' || globalIndices.has(symbol) ? bucket : marketDateTime(date, profile.sessionOpenMinutes, profile);
    const [open, high, low, close] = values.slice(1, 5).map(value => value.trim() ? Number(value) : NaN);
    const volumeUnknown = !values[5]!.trim();
    const volume = volumeUnknown ? 0 : Number(values[5]);
    if (volumeUnknown) missingVolumeAt.push(time);
    const noTrade = /\.TW(?:O)?$/.test(symbol) && !volumeUnknown && volume === 0
      && open === high && high === low && low === close;
    bars.push({ time, open: open!, high: high!, low: low!, close: close!, volume,
      ...(noTrade ? { noTrade: true } : {}), ...(volumeUnknown ? { volumeUnknown: true } : {}) });
  }
  return usableBarResult({ bars, missingVolumeAt, source: ARCHIVE_SOURCE, session: 'regular', delayed: true,
    adjusted: true, priceBasis: 'split-adjusted', dataState: 'delayed', market: getMarketProfile(symbol) }, symbol, '1D');
}

function validDate(value: unknown): value is string {
  return typeof value === 'string' && DATE.test(value) && Number.isFinite(Date.parse(value))
    && new Date(value).toISOString().slice(0, 10) === value;
}
export function parseArchiveIndex(raw: unknown, symbol: string): ArchiveEntry | null {
  if (raw === null) return null;
  const item = raw as Partial<ArchiveEntry> | null;
  const market = archiveBucket(symbol);
  if (!item || item.version !== 1 || item.symbol !== symbol || item.market !== market
    || item.path !== `${market}/${encodeURIComponent(symbol)}` || !validDate(item.firstDate)
    || !validDate(item.lastDate) || item.firstDate > item.lastDate || !item.years
    || typeof item.years !== 'object' || Array.isArray(item.years) || !Object.keys(item.years).length)
    throw new Error('封存個股 index 身分、日期或路徑不符');
  const years = Object.entries(item.years);
  for (const [year, detail] of years) {
    if (!/^\d{4}$/.test(year) || year < item.firstDate.slice(0, 4) || year > item.lastDate.slice(0, 4)
      || !detail || !/^[a-f0-9]{64}$/.test(detail.sha256) || !validDate(detail.firstDate) || !validDate(detail.lastDate)
      || !detail.firstDate.startsWith(year + '-') || !detail.lastDate.startsWith(year + '-')
      || detail.firstDate > detail.lastDate || detail.firstDate < item.firstDate || detail.lastDate > item.lastDate
      || !Number.isSafeInteger(detail.rows) || detail.rows < 1 || !Number.isSafeInteger(detail.csvBytes) || detail.csvBytes < 1)
      throw new Error('封存個股 index 年度明細不符');
  }
  if (years.map(([, detail]) => detail.firstDate).sort()[0] !== item.firstDate
    || years.map(([, detail]) => detail.lastDate).sort().at(-1) !== item.lastDate)
    throw new Error('封存個股 index 年度日期不符');
  return item as ArchiveEntry;
}

export class KlineArchive {
  private readonly indexes = new Map<string, Promise<ArchiveEntry | null>>();
  private indexDay = '';
  private readonly advanceChecks = new Map<string, number>();
  private readonly years = new Map<string, Promise<BarResult>>();
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private readonly base: string;
  constructor(private readonly options: ArchiveOptions = {}) {
    this.fetcher = options.fetcher ?? ((url, init) => fetch(url, init));
    this.now = options.now ?? Date.now;
    this.base = options.baseUrl ?? ARCHIVE_BASE;
  }
  private async request<T>(path: string, read: (response: Response) => Promise<T>, reload = false): Promise<T> {
    const owner = this.options.page ?? (typeof window === 'undefined' ? undefined : window);
    const navigation = new AbortController();
    const leave = () => navigation.abort();
    // WebKit cancels network loads *before* pagehide, rejecting them as TypeError.
    // Abort explicitly first so ArchiveFirstProvider can distinguish leaving from
    // an unavailable archive. Keep listeners through body consumption as well.
    owner?.addEventListener('beforeunload', leave, { once: true });
    owner?.addEventListener('pagehide', leave, { once: true });
    const signal = AbortSignal.any([navigation.signal, AbortSignal.timeout(this.options.timeoutMs ?? 8000)]);
    try {
      // The raw branch's index and CSV can be cached separately. Reload the
      // browser cache and give intermediaries a distinct URL on the retry.
      const url = this.base + path + (reload ? `?archive-reload=${this.now()}` : '');
      const response = await this.fetcher(url, reload ? { signal, cache: 'reload' } : { signal });
      const value = await read(response);
      signal.throwIfAborted();
      return value;
    } catch (error) {
      // Some engines report a transport TypeError even after explicit abort.
      signal.throwIfAborted();
      throw error;
    } finally {
      owner?.removeEventListener('beforeunload', leave);
      owner?.removeEventListener('pagehide', leave);
    }
  }
  private loadIndex(symbol: string, rejectedIndex?: Promise<ArchiveEntry | null>): Promise<ArchiveEntry | null> {
    const day = new Date(this.now()).toISOString().slice(0, 10), key = `${day}:${symbol}`;
    if (this.indexDay !== day) { this.indexes.clear(); this.indexDay = day; }
    let pending = this.indexes.get(key);
    const reload = rejectedIndex !== undefined && (pending === rejectedIndex || !pending);
    if (!pending || reload) {
      const market = archiveBucket(symbol);
      const load = async () => {
        // Index filenames are encoded on disk; encode '%' again for HTTP.
        const path = `index/${market}/${encodeURIComponent(encodeURIComponent(symbol))}.json`;
        return this.request(path, async response => {
          if (response.status === 404) return null;
          if (!response.ok) throw new Error(`永久封存 index 讀取失敗（HTTP ${response.status}）`);
          return parseArchiveIndex(await response.json(), symbol);
        }, reload);
      };
      if (this.options.cache === false) pending = load();
      else {
        const provider = { id: 'kline-archive-index', cacheVersion: `${this.base}:${market === 'global' ? 'global-v1' : 'v1'}:${day}`, supportedTimeframes: ['1D'] as const,
          getBars: async (): Promise<BarResult> => { throw new Error('Index has no bars'); },
          getQuote: async (): Promise<Quote> => { throw new Error('Index has no quote'); } };
        const cached = new CachedMarketDataProvider(provider, { ...this.options.cache, now: this.now,
          ttlMs: Date.parse(day + 'T00:00:00Z') + DAY * 1000 - this.now(), maxEntries: this.options.cache?.maxEntries ?? 10000 });
        pending = cached.getDocument(symbol, load, value => parseArchiveIndex(value, symbol), reload)
          .finally(() => cached.close().catch(() => undefined));
      }
      this.indexes.set(key, pending);
      // An aborted or failed read can be retried on this same document.
      void pending.catch(() => {
        if (this.indexes.get(key) === pending) this.indexes.delete(key);
      });
      // Covers the complete public TW/US catalog, including visitors without IDB.
      while (this.indexes.size > 10000) this.indexes.delete(this.indexes.keys().next().value!);
    }
    return pending;
  }
  async getDaily(symbolInput: string, range?: MarketRange, signal?: AbortSignal): Promise<BarResult | null> {
    const symbol = normalizeSymbol(symbolInput);
    signal?.throwIfAborted();
    // Existing workspace charts still own their provider and drawing anchors.
    return globalIndices.has(symbol) ? null : this.readDaily(symbol, range, signal);
  }

  /** World comparison only: the caller supplies a bounded local trading-date window. */
  async getGlobalIndexDaily(symbolInput: string, range: { from: number; to?: number }, signal?: AbortSignal): Promise<BarResult | null> {
    const symbol = normalizeSymbol(symbolInput);
    signal?.throwIfAborted();
    return globalIndices.has(symbol) ? this.readDaily(symbol, range, signal) : null;
  }

  /** A settled regular quote may arrive before its OHLC. Recheck the free public
   * archive, not the paid/private feed, and accept only hash-verified daily rows. */
  async getDailyThrough(symbolInput: string, day: string, signal?: AbortSignal): Promise<BarResult | null> {
    const symbol = normalizeSymbol(symbolInput);
    signal?.throwIfAborted();
    if (!validDate(day) || archiveBucket(symbol) !== 'us') return null;
    return this.readDaily(symbol, undefined, signal, day);
  }

  private async readDaily(symbol: string, range?: MarketRange, signal?: AbortSignal, through?: string): Promise<BarResult | null> {
    signal?.throwIfAborted();
    let index = this.loadIndex(symbol);
    let entry = await index;
    let reloadYears = false;
    signal?.throwIfAborted();
    if (!entry) return null;
    if (through && entry.lastDate < through) {
      const now = this.now(), key = `${symbol}:${through}`;
      const lastCheck = this.advanceChecks.get(key);
      if (lastCheck === undefined || now - lastCheck >= ADVANCE_RECHECK_MS) {
        this.advanceChecks.delete(key);
        this.advanceChecks.set(key, now);
        while (this.advanceChecks.size > 512) this.advanceChecks.delete(this.advanceChecks.keys().next().value!);
        index = this.loadIndex(symbol, index);
        const refreshed = await index.catch((error: unknown) => {
          if (error instanceof Error && error.name === 'AbortError') throw error;
          return null;
        });
        signal?.throwIfAborted();
        if (refreshed && refreshed.lastDate > entry.lastDate) {
          entry = refreshed;
          reloadYears = true;
        }
      }
    }
    // The published closure policy only covers US/TW, not overseas venues.
    const policyRequest = entry.market === 'global' ? null : loadMarketClosures(this.fetcher,this.now());
    const splitRequest = entry.market === 'tw' ? loadTwArchiveSplits(this.fetcher, this.now()) : null;
    const inRange = (bar: Bar) => (range?.from === undefined || bar.time >= range.from) && (range?.to === undefined || bar.time <= range.to);
    const loadYears = async (snapshot: ArchiveEntry, reload = false) => {
      const first = range?.from === undefined ? 0 : new Date(range.from * 1000).getUTCFullYear();
      const last = range?.to === undefined ? 9999 : new Date(range.to * 1000).getUTCFullYear();
      const years = Object.keys(snapshot.years).map(Number).filter(year => year >= first && year <= last).sort((a, b) => a - b);
      const [requested, splits, policy] = await Promise.all([
        Promise.allSettled(years.map(year => this.loadYear(symbol, year, snapshot, reload))), splitRequest, policyRequest,
      ]);
      const proofs = splits?.[symbol] ?? [];
      const closed = policy ? closedMarketDates(symbol, policy) : new Set<string>();
      const firstBar = proofs.length && requested.flatMap(year => year.status === 'fulfilled' ? year.value.bars : [])
        .find(bar => inRange(bar) && !closed.has(calendarDate(bar.time, getMarketProfile(symbol))));
      const extra = new Set<number>();
      if (firstBar) {
        const firstDay = calendarDate(firstBar.time, getMarketProfile(symbol));
        for (const proof of proofs) {
          if (firstDay > proof.throughDate) continue;
          for (const stamp of [proof.preDate, proof.effectiveDate]) {
            const year = Number(stamp.slice(0, 4));
            if (!years.includes(year)) extra.add(year);
          }
        }
      }
      const witnesses = await Promise.allSettled([...extra].map(async year => {
        if (!snapshot.years[year]) throw new Error('封存缺少分割見證年度');
        return this.loadYear(symbol, year, snapshot, reload);
      }));
      // Evidence is optional. Only request-range failures affect completeness or trigger index refresh.
      signal?.throwIfAborted();
      const aborted = requested.find(result => result.status === 'rejected' && result.reason?.name === 'AbortError');
      if (aborted?.status === 'rejected') throw aborted.reason;
      return { requested, witnesses, closed, proofs };
    };
    let results = await loadYears(entry, reloadYears);
    if (results.requested.some(result => result.status === 'rejected' && result.reason instanceof ArchiveYearHashError)) {
      // Either side can be stale. Refresh the index once, then trust only years
      // matching it. Already verified years are reused by their hash-keyed cache.
      const refreshed = await this.loadIndex(symbol, index).catch((error: unknown) => {
        if (error instanceof Error && error.name === 'AbortError') throw error;
        return null;
      });
      signal?.throwIfAborted();
      if (refreshed) results = await loadYears(refreshed, true);
    }
    const valid = results.requested.flatMap(result => result.status === 'fulfilled' ? [result.value] : []);
    if (!valid.length) throw new Error('此代號的封存年度檔暫時無法讀取');
    signal?.throwIfAborted();
    const { witnesses, closed, proofs } = results;
    const all = valid.flatMap(result => result.bars);
    const evidence = witnesses.flatMap(year => year.status === 'fulfilled' ? year.value.bars : []);
    const projected = adjustTwArchiveBars(withoutClosedDates(all,symbol,closed), symbol, proofs,
      withoutClosedDates(evidence,symbol,closed));
    const bars = projected.filter(inRange);
    if (!bars.length) throw new Error('此區間沒有有效封存資料');
    const missing = valid.flatMap(result => result.missingVolumeAt ?? []).filter(time => bars.some(bar => bar.time === time));
    const incomplete = results.requested.some(result => result.status === 'rejected');
    return usableBarResult({ ...valid[0]!, bars, missingVolumeAt: missing, asOf: this.now() / 1000, closedSessions: [...closed],
      archive: { lastDate: new Date(bars.at(-1)!.time * 1000).toISOString().slice(0, 10), status: 'archive', incomplete },
      source: archiveSource(incomplete) + (projected.length < all.length ? ' · 已排除全市場休市日' : '') }, symbol, '1D');
  }
  private loadYear(symbol: string, year: number, entry: ArchiveEntry, reload: boolean): Promise<BarResult> {
    const current = year >= new Date(this.now()).getUTCFullYear();
    const sha = entry.years[String(year)]!.sha256;
    const version = `${sha}${current ? ':' + new Date(this.now()).toISOString().slice(0, 10) : ''}`;
    const key = `${symbol}:${year}:${version}`;
    let pending = this.years.get(key);
    if (!pending) {
      const load = async (): Promise<BarResult> => {
        const text = await this.request(`${entry.path}/${year}.csv`, async response => {
          if (!response.ok) throw new Error(`永久封存讀取失敗（HTTP ${response.status}）`);
          return response.text();
        }, reload);
        const hash = [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))].map(byte => byte.toString(16).padStart(2, '0')).join('');
        if (hash !== sha) throw new ArchiveYearHashError('封存年度檔 SHA-256 不符');
        return { ...parseArchiveCsv(text, symbol, year), asOf: this.now() / 1000 };
      };
      const provider = { id: 'kline-archive-year', cacheVersion: `${entry.market === 'global' ? 'world-index-date-v1' : 'archive-volume-receipt-v3'}:${year}:${version}`, supportedTimeframes: ['1D'] as const,
        getBars: load, getQuote: async (): Promise<Quote> => { throw new Error('Archive year has no quote endpoint'); } };
      if (this.options.cache === false) pending = load();
      else {
        const cached = new CachedMarketDataProvider(provider, {
          ...this.options.cache, now: this.now, ttlMs: current ? DAY * 1000 : 3650 * DAY * 1000,
        });
        pending = cached.getBars(symbol, '1D', { from: Date.UTC(year, 0, 1) / 1000, to: Date.UTC(year + 1, 0, 1) / 1000 - 1 })
          .finally(() => cached.close().catch(() => undefined));
      }
      this.years.set(key, pending);
      void pending.catch(() => { if (this.years.get(key) === pending) this.years.delete(key); });
      while (this.years.size > 400) this.years.delete(this.years.keys().next().value!);
    }
    return pending;
  }
}

// Conservative candidate thresholds: a minimum of five distinct overlapping
// sessions, a >= 1.15x basis difference and 80% agreement within a 1.02x band.
// Log ratios make forward and reverse splits symmetric.
const PRICE_BASIS_TOLERANCE = Math.log(1.02);
const RATIO_ROUNDING = 4 * Number.EPSILON;

export function samePriceBasis(logRatio: number): boolean {
  return Math.abs(logRatio) <= PRICE_BASIS_TOLERANCE + RATIO_ROUNDING;
}

export function consistentSplitRatio(ratios: number[]): boolean {
  if (ratios.length < 5) return false;
  ratios.sort((a, b) => a - b);
  const middle = Math.floor(ratios.length / 2);
  const median = (ratios[middle]! + ratios[Math.floor((ratios.length - 1) / 2)]!) / 2;
  if (Math.abs(median) + RATIO_ROUNDING < Math.log(1.15)) return false;
  const agreement = ratios.filter(ratio => samePriceBasis(ratio - median)).length;
  return agreement >= Math.ceil(ratios.length * 0.8);
}

/** Compare the same session date, independent of each provider's daily timestamp convention.
 * Existing archive rows win; only absent sessions are appended. A split uses Yahoo's whole segment.
 */
export function mergeArchiveDaily(archived: readonly Bar[], recent: readonly Bar[], symbol: string, archivedThrough?: string,
  closed: ReadonlySet<string> = closedMarketDates(symbol)): { bars: Bar[]; splitMismatch: boolean; withheldRecent?: true } {
  archived = withoutClosedDates(archived,symbol,closed);
  recent = withoutClosedDates(recent,symbol,closed);
  const market = getMarketProfile(symbol);
  const old = new Map(archived.map(bar => [calendarDate(bar.time, market), bar]));
  const cutoff = archivedThrough ?? (archived.at(-1) ? calendarDate(archived.at(-1)!.time, market) : '');
  // A split-adjustment mismatch changes the price basis across sessions, not
  // just a single high/low. Count each overlapping session at most once.
  const ratios = new Map<string, number>();
  for (const bar of recent) {
    const day = calendarDate(bar.time, market);
    const baseline = day <= cutoff ? old.get(day) : undefined;
    if (!baseline || !Number.isFinite(baseline.close) || baseline.close <= 0
      || !Number.isFinite(bar.close) || bar.close <= 0) continue;
    ratios.set(day, Math.log(bar.close / baseline.close));
  }
  const splitMismatch = consistentSplitRatio([...ratios.values()]);
  if (splitMismatch) return { bars: [...recent], splitMismatch: true };
  const overlaps = [...ratios].sort(([a], [b]) => a.localeCompare(b));
  let withheldRecent = false;
  for (const bar of recent) {
    const day = calendarDate(bar.time, market);
    if (old.has(day) && day <= cutoff) continue;
    // Inconclusive evidence never justifies replacing the archive. Check the
    // overlap adjacent to each insertion so a split inside the window cannot
    // mix two bases on either side of the join.
    const after = overlaps.findIndex(([date]) => date > day);
    const left = after < 0 ? overlaps.at(-1) : overlaps[after - 1];
    const right = after < 0 ? undefined : overlaps[after];
    if ((left && !samePriceBasis(left[1])) || (right && !samePriceBasis(right[1]))) {
      withheldRecent = true;
      continue;
    }
    old.set(day, bar);
  }
  const merged = [...old.values()].sort((a, b) => a.time - b.time);
  return { bars: merged, splitMismatch: false, ...(withheldRecent ? { withheldRecent: true } : {}) };
}

let shared: KlineArchive | undefined;
export function klineArchive(): KlineArchive { return shared ??= new KlineArchive(); }
