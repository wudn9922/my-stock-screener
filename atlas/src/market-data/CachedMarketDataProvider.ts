import { usGridStart, usGridMinutes } from './usIntradayGrid';
import { carryYahooVolumeBound } from './YahooVolumeCarry';
import { supportsTwRealtime } from './twRealtime';
import { isTaiwanNativeInterval } from './taiwanIntradayClock';
import { storageName } from '../app/HostingMode';
import { getStorageContextKey, persistentDatabaseName } from '../auth/storage';
import { openDB, type DBSchema, type IDBPDatabase } from 'idb';
import type {
  BarResult,
  CacheStatus,
  CorporateEventsResult,
  MarketDataProvider,
  MarketRange,
  Bar,
  Quote,
  Timeframe,
} from './MarketDataProvider';
import { twVolumeCapability } from './YahooIntervals';
import { normalizeSymbol } from './MarketDataProvider';
import {
  getMarketProfile,
  isSessionCloseObservation,
  sameMarketProfile,
  US_SYMBOL_REGEX,
  SESSION_CLOSE_SOURCE_QUALIFIER,
} from './MarketProfile';
import { MarketDataUnavailableError } from './ProviderErrors';
import { isMarketQuotaError } from './marketProxyAccess';
import { isQuarantinedBar, usableBarResult } from './KlineIntegrity';

export const MARKET_CACHE_DATABASE = storageName('atlas-market-cache');
export const MARKET_CACHE_VERSION = 1;
export const DEFAULT_DEMO_TTL_MS = 24 * 60 * 60 * 1000;
export const DEFAULT_YAHOO_TTL_MS = 60 * 1000;
const DEFAULT_MAX_ENTRIES = 150;

type CacheKind = 'bars' | 'quote' | 'events' | 'document';
interface PublicDocument { symbol: string; document: unknown }
type CacheValue = BarResult | Quote | CorporateEventsResult | PublicDocument;
const incompleteArchive = (value: CacheValue): boolean => 'bars' in value && value.archive?.incomplete === true;

interface NormalizedRange {
  from: number | null;
  to: number | null;
}

interface CacheIdentity {
  key: string;
  providerId: string;
  symbol: string;
  kind: CacheKind;
  timeframe: string;
  range: NormalizedRange;
}

interface MarketCacheEntry extends CacheIdentity {
  createdAt: number;
  expiresAt: number;
  value: CacheValue;
}

interface MarketCacheSchema extends DBSchema {
  entries: {
    key: string;
    value: MarketCacheEntry;
  };
}

export interface CachedMarketDataOptions {
  dbName?: string;
  ttlMs?: number;
  maxEntries?: number;
  now?: () => number;
}

export class MarketCacheCorruptionError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'MarketCacheCorruptionError';
  }
}

function normalizeRange(range?: MarketRange): NormalizedRange {
  const from = range?.from ?? null;
  const to = range?.to ?? null;
  if ((from !== null && !Number.isFinite(from)) || (to !== null && !Number.isFinite(to))) {
    throw new Error('Market data range must contain finite timestamps');
  }
  if (from !== null && to !== null && from > to) throw new Error('Market data range is reversed');
  return { from, to };
}

function makeIdentity(
  providerId: string,
  symbolInput: string,
  kind: CacheKind,
  timeframe: string,
  range: NormalizedRange,
): CacheIdentity {
  const symbol = normalizeSymbol(symbolInput);
  // Do not revive pre-fix Taiwan interval rows (including stale/offline fallbacks).
  const version = kind === 'bars' && isTaiwanNativeInterval(getMarketProfile(symbol), timeframe) ? ['session-grid-v1'] : [];
  if (kind === 'bars' && ['15m', '30m', '1H'].includes(timeframe) && US_SYMBOL_REGEX.test(symbol) && getMarketProfile(symbol).market === 'US')
    version.push('us-native-quote-grid-v1');
  // Unchecked US 5m entries cannot be used for RVOL, even via the offline fallback.
  if (kind === 'bars' && timeframe === '5m' && US_SYMBOL_REGEX.test(symbol) && getMarketProfile(symbol).market === 'US')
    version.push('us-volume-bound-v1');
  // Otherwise stale/offline Yahoo results could still show yesterday's post-close stub.
  // Leave daily, index, TW and non-Yahoo caches alone.
  if (kind === 'bars' && usGridMinutes(timeframe) && getMarketProfile(symbol).market === 'US' &&
      US_SYMBOL_REGEX.test(symbol) && /^(?:yahoo|edge-yahoo|screener|snapshot)(?::|$)/.test(providerId))
    version.push('us-session-end-v1');
  // Old tabs treat unknown volume as zero. Never share their normalized TW 5m bars in IndexedDB.
  const capability = kind === 'bars' ? twVolumeCapability(symbol, timeframe) : undefined;
  const key = JSON.stringify([providerId, symbol, kind, timeframe, range.from, range.to, ...version, ...(capability ? [capability] : []),
    ...(kind === 'bars' && supportsTwRealtime(symbol, timeframe) ? ['twRealtime=off-v1'] : [])]);
  return { key, providerId, symbol, kind, timeframe, range };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function validateMarket(value: unknown, expectedSymbol: string): void {
  const expected = getMarketProfile(expectedSymbol);
  if (expected.market === 'TW' && !sameMarketProfile(value, expected)) {
    throw new MarketCacheCorruptionError('Taiwan market data is missing or has mismatched market metadata');
  }
  if (value !== undefined && !sameMarketProfile(value, expected)) {
    throw new MarketCacheCorruptionError('Market metadata does not match the requested symbol');
  }
}

function validateQuote(value: unknown, expectedSymbol: string): void {
  if (!isObject(value) || value.symbol !== expectedSymbol) {
    throw new MarketCacheCorruptionError('Cached quote does not match the requested symbol');
  }
  if (
    typeof value.price !== 'number' || !Number.isFinite(value.price) || value.price <= 0 ||
    ![value.change, value.changePercent, value.asOf].every(part => typeof part === 'number' && Number.isFinite(part)) ||
    (value.retrievedAt !== undefined && (typeof value.retrievedAt !== 'number' || !Number.isFinite(value.retrievedAt)))
  ) {
    throw new MarketCacheCorruptionError('Cached quote has invalid numeric fields');
  }
  validateMarket(value.market, expectedSymbol);
}

function validateValue(
  kind: CacheKind,
  value: unknown,
  expectedSymbol: string,
  timeframe?: string,
): asserts value is CacheValue {
  if (!isObject(value)) throw new MarketCacheCorruptionError('Cached market data is not an object');
  if (kind === 'document') {
    if (value.symbol !== expectedSymbol || !Object.hasOwn(value, 'document')) throw new MarketCacheCorruptionError('Cached public document has invalid identity');
    return;
  }
  if (kind === 'bars') {
    if (
      !Array.isArray(value.bars) ||
      typeof value.source !== 'string' ||
      !['regular', 'extended'].includes(String(value.session)) ||
      typeof value.delayed !== 'boolean' ||
      typeof value.adjusted !== 'boolean'
    ) {
      throw new MarketCacheCorruptionError('Cached bars have an invalid result shape');
    }
    validateMarket(value.market, expectedSymbol);
    if (value.quote !== undefined) validateQuote(value.quote, expectedSymbol);
    for (const bar of value.bars) {
      if (isObject(bar) && typeof bar.time === 'number' && isQuarantinedBar(expectedSymbol, bar.time, timeframe as Timeframe)) continue;
      if (
        !isObject(bar) ||
        typeof bar.time !== 'number' ||
        !Number.isFinite(bar.time) ||
        bar.time <= 0 ||
        !Number.isInteger(bar.time) ||
        ![bar.open, bar.high, bar.low, bar.close, bar.volume].every(
          (part) => typeof part === 'number' && Number.isFinite(part) && part >= 0,
        ) ||
        (bar.high as number) < Math.max(bar.open as number, bar.close as number, bar.low as number) ||
        (bar.low as number) > Math.min(bar.open as number, bar.close as number, bar.high as number)
      ) {
        throw new MarketCacheCorruptionError('Cached bars contain invalid values');
      }
    }
    for (let index = 1; index < value.bars.length; index++) {
      if ((value.bars[index - 1].time as number) >= (value.bars[index].time as number)) {
        throw new MarketCacheCorruptionError('Cached bars are not strictly time sorted');
      }
    }
    if (value.sessionCloseObservations !== undefined) {
      if (!Array.isArray(value.sessionCloseObservations)) {
        throw new MarketCacheCorruptionError('Cached session-close observations are invalid');
      }
      const observations = value.sessionCloseObservations;
      if (new Set(observations).size !== observations.length) {
        throw new MarketCacheCorruptionError('Cached session-close observations are duplicated');
      }
      if (observations.length) {
        const market = getMarketProfile(expectedSymbol);
        if (
          market.market !== 'TW' ||
          ['1D', '1W', '1M'].includes(timeframe ?? '') ||
          !value.source.includes(SESSION_CLOSE_SOURCE_QUALIFIER)
        ) {
          throw new MarketCacheCorruptionError('Cached session-close observations have invalid provenance');
        }
        for (const time of observations) {
          if (typeof time !== 'number' || !Number.isFinite(time) || !Number.isInteger(time) || time <= 0) {
            throw new MarketCacheCorruptionError('Cached session-close observation time is invalid');
          }
          const bar = value.bars.find(candidate => candidate.time === time);
          if (!bar || !isSessionCloseObservation(bar as unknown as Bar, market)) {
            throw new MarketCacheCorruptionError('Cached session-close observation does not match a source bar');
          }
        }
      }
    }
    if (value.intradayQuoteObservation !== undefined) {
      const observation = value.intradayQuoteObservation;
      const last = value.bars.at(-1);
      if (!isObject(observation) || getMarketProfile(expectedSymbol).market !== 'US'
        || typeof observation.time !== 'number' || !Number.isSafeInteger(observation.time) || observation.time <= 0
        || usGridStart(observation.time, timeframe) === observation.time || !last || last.time !== usGridStart(observation.time, timeframe)
        || typeof observation.price !== 'number' || !Number.isFinite(observation.price) || observation.price <= 0
        || typeof value.asOf !== 'number' || observation.time > value.asOf) {
        throw new MarketCacheCorruptionError('Cached intraday quote observation is invalid');
      }
    }
    if (
      (value.asOf !== undefined &&
        (typeof value.asOf !== 'number' || !Number.isFinite(value.asOf))) ||
      (value.latestBarAt !== undefined &&
        (typeof value.latestBarAt !== 'number' || !Number.isFinite(value.latestBarAt))) ||
      (value.latestBarAt !== undefined &&
        value.bars.length > 0 &&
        value.latestBarAt !== value.bars[value.bars.length - 1].time)
    ) {
      throw new MarketCacheCorruptionError('Cached bar result has invalid time metadata');
    }
  } else if (kind === 'quote') {
    validateQuote(value, expectedSymbol);
  } else {
    if (
      !['available', 'unavailable'].includes(String(value.status)) ||
      !Array.isArray(value.events) ||
      typeof value.source !== 'string' ||
      (value.status === 'available' &&
        (typeof value.asOf !== 'number' || !Number.isFinite(value.asOf))) ||
      (value.status === 'unavailable' &&
        value.asOf !== undefined &&
        (typeof value.asOf !== 'number' || !Number.isFinite(value.asOf)))
    ) {
      throw new MarketCacheCorruptionError('Cached corporate events have an invalid result shape');
    }
    for (const event of value.events) {
      if (
        !isObject(event) ||
        event.symbol !== expectedSymbol ||
        !['dividend', 'split'].includes(String(event.type)) ||
        ![event.time, event.value].every(
          (part) => typeof part === 'number' && Number.isFinite(part),
        ) ||
        (event.time as number) <= 0 ||
        typeof event.source !== 'string' ||
        (event.currency !== undefined && typeof event.currency !== 'string') ||
        (event.numerator !== undefined &&
          (typeof event.numerator !== 'number' || !Number.isFinite(event.numerator))) ||
        (event.denominator !== undefined &&
          (typeof event.denominator !== 'number' || !Number.isFinite(event.denominator))) ||
        (event.type === 'split' &&
          (typeof event.numerator !== 'number' ||
            !Number.isFinite(event.numerator) ||
            event.numerator <= 0 ||
            typeof event.denominator !== 'number' ||
            !Number.isFinite(event.denominator) ||
            event.denominator <= 0))
      ) {
        throw new MarketCacheCorruptionError('Cached corporate events contain invalid values');
      }
    }
    if (value.status === 'unavailable' && value.events.length) {
      throw new MarketCacheCorruptionError('Unavailable corporate events cannot contain events');
    }
  }
}

function assertIdentity(entry: MarketCacheEntry, expected: CacheIdentity): void {
  if (
    entry.key !== expected.key ||
    entry.providerId !== expected.providerId ||
    entry.symbol !== expected.symbol ||
    entry.kind !== expected.kind ||
    entry.timeframe !== expected.timeframe ||
    entry.range?.from !== expected.range.from ||
    entry.range?.to !== expected.range.to ||
    !Number.isFinite(entry.createdAt) ||
    !Number.isFinite(entry.expiresAt)
  ) {
    throw new MarketCacheCorruptionError('Cached market data does not match its request key');
  }
  validateValue(expected.kind, entry.value, expected.symbol, expected.timeframe);
}

function clone<T>(value: T): T {
  return structuredClone(value);
}

function sourceWithCacheLabel(source: unknown, status: CacheStatus): string | undefined {
  if (typeof source !== 'string') return undefined;
  if (status === 'fresh') return source;
  const label = status === 'stale' ? 'STALE OFFLINE CACHE' : 'cached';
  return `${source} · ${label}`;
}

function labelValue<T extends CacheValue>(value: T, status: CacheStatus): T {
  const result = clone(value);
  if (!isObject(result)) return result;
  if ('cacheStatus' in result) result.cacheStatus = status;
  else result.cacheStatus = status;
  const source = sourceWithCacheLabel(result.source, status);
  if (source) result.source = source;
  return result as T;
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException
    ? error.name === 'AbortError'
    : isObject(error) && error.name === 'AbortError';
}

function isUnavailable(error: unknown): boolean {
  // A quota refusal keeps showing the last cached copy; signed out never does (the login prompt shows).
  if (error instanceof MarketDataUnavailableError || isMarketQuotaError(error)) return true;
  if (error instanceof TypeError) {
    return /fetch|network|offline|connection|load failed/i.test(error.message);
  }
  return false;
}

function createDatabase(dbName: string): Promise<IDBPDatabase<MarketCacheSchema>> {
  return openDB<MarketCacheSchema>(dbName, MARKET_CACHE_VERSION, {
    upgrade(db) {
      if (!db.objectStoreNames.contains('entries')) db.createObjectStore('entries', { keyPath: 'key' });
    },
  });
}

/** Adds a bounded, TTL-based IndexedDB cache around any normalized provider. */
export class CachedMarketDataProvider implements MarketDataProvider {
  readonly id: string;
  readonly supportedTimeframes: readonly Timeframe[];
  readonly capabilities: MarketDataProvider['capabilities'];
  private readonly dbName: string;
  private readonly ttlMs: number;
  private readonly maxEntries: number;
  private readonly now: () => number;
  private readonly cacheIdentity: string;
  private readonly inFlight = new Map<string, Promise<CacheValue>>();
  private readonly revisions = new Map<string, number>();
  private dbPromise?: Promise<IDBPDatabase<MarketCacheSchema>>;
  private context = getStorageContextKey();
  private memory = new Map<string, MarketCacheEntry>();

  constructor(
    private readonly provider: MarketDataProvider,
    options: CachedMarketDataOptions = {},
  ) {
    this.id = provider.id;
    this.cacheIdentity = provider.cacheVersion ? `${provider.id}:${provider.cacheVersion}` : provider.id;
    this.supportedTimeframes = provider.supportedTimeframes;
    this.capabilities = provider.capabilities;
    this.dbName = options.dbName ?? MARKET_CACHE_DATABASE;
    this.ttlMs = options.ttlMs ?? (provider.id === 'demo' ? DEFAULT_DEMO_TTL_MS : DEFAULT_YAHOO_TTL_MS);
    this.maxEntries = options.maxEntries ?? DEFAULT_MAX_ENTRIES;
    this.now = options.now ?? Date.now;
    if (!Number.isFinite(this.ttlMs) || this.ttlMs < 0) throw new Error('Cache TTL must be nonnegative');
    if (!Number.isInteger(this.maxEntries) || this.maxEntries < 1) {
      throw new Error('Cache maxEntries must be a positive integer');
    }
  }

  async getBars(
    symbol: string,
    timeframe: Timeframe,
    range?: MarketRange,
    signal?: AbortSignal,
  ): Promise<BarResult> {
    signal?.throwIfAborted();
    if (!this.supportedTimeframes.includes(timeframe)) throw new Error('Unsupported timeframe');
    const normalizedRange = normalizeRange(range);
    const identity = makeIdentity(this.cacheIdentity, symbol, 'bars', timeframe, normalizedRange);
    const result = await this.request(
      identity,
      () => this.provider.getBars(identity.symbol, timeframe, range),
      signal,
    );
    return usableBarResult(result as BarResult, identity.symbol, timeframe);
  }

  async getQuote(symbol: string, signal?: AbortSignal): Promise<Quote> {
    signal?.throwIfAborted();
    const identity = makeIdentity(this.cacheIdentity, symbol, 'quote', '1D', { from: null, to: null });
    const result = await this.request(identity, () => this.provider.getQuote(identity.symbol), signal);
    return result as Quote;
  }

  /** Small public archive indexes share the existing account-scoped database and grant rules. */
  async getDocument<T>(symbol: string, load: () => Promise<unknown>, parse: (value: unknown) => T, reload = false): Promise<T> {
    const identity = makeIdentity(this.cacheIdentity, symbol, 'document', '1D', { from: null, to: null });
    const result = await this.request(identity, async () => ({ symbol: identity.symbol, document: parse(await load()) }), undefined, reload);
    return parse((result as PublicDocument).document);
  }

  async refreshBars(symbol: string, timeframe: Timeframe, signal?: AbortSignal): Promise<BarResult> {
    signal?.throwIfAborted();
    const context = this.ensureContext();
    const identity = makeIdentity(this.cacheIdentity, symbol, 'bars', timeframe, { from: null, to: null });
    const revision = (this.revisions.get(identity.symbol) ?? 0) + 1;
    this.revisions.set(identity.symbol, revision);
    for (const [key] of this.inFlight) {
      if (JSON.parse(key)[1] === identity.symbol) this.inFlight.delete(key);
    }
    // Read the old witness even when manually replacing an expired entry.
    const previous = timeframe === '5m' && getMarketProfile(identity.symbol).market === 'US'
      ? await this.read(identity, context).catch(() => undefined) : undefined;
    signal?.throwIfAborted();
    this.assertContext(context);
    const raw = this.provider.refreshBars
      ? await this.provider.refreshBars(identity.symbol, timeframe, signal)
      : await this.provider.getBars(identity.symbol, timeframe, undefined, signal);
    signal?.throwIfAborted();
    this.assertContext(context);
    if (this.revisions.get(identity.symbol) !== revision) throw new DOMException('Superseded refresh', 'AbortError');
    validateValue('bars', raw, identity.symbol, timeframe);
    const prior = previous?.value;
    const fresh = labelValue(usableBarResult(carryYahooVolumeBound(identity.symbol, raw, prior && 'bars' in prior ? prior : undefined), identity.symbol, timeframe), 'fresh');
    try {
      await this.write(identity, fresh, context);
      if (fresh.quote && !incompleteArchive(fresh)) {
        await this.write(makeIdentity(this.cacheIdentity, identity.symbol, 'quote', '1D', { from: null, to: null }), fresh.quote, context);
      }
    } catch {
      // Disposable cache failure must not hide a successfully refreshed chart.
    }
    return fresh;
  }

  async getSymbolTimeframes(symbol: string, signal?: AbortSignal): Promise<readonly Timeframe[]> {
    signal?.throwIfAborted();
    const normalizedSymbol = normalizeSymbol(symbol);
    const getTimeframes = this.provider.getSymbolTimeframes;
    if (!getTimeframes) return this.supportedTimeframes;
    const result = await getTimeframes.call(this.provider, normalizedSymbol, signal);
    signal?.throwIfAborted();
    return this.supportedTimeframes.filter((timeframe) => result.includes(timeframe));
  }

  /** Optional provider support is exposed as a normalized unavailable status when absent. */
  async getCorporateEvents(
    symbol: string,
    range?: MarketRange,
    signal?: AbortSignal,
  ): Promise<CorporateEventsResult> {
    signal?.throwIfAborted();
    const normalizedRange = normalizeRange(range);
    const identity = makeIdentity(this.cacheIdentity, symbol, 'events', '1D', normalizedRange);
    const getEvents = (this.provider as MarketDataProvider & {
      getCorporateEvents?: (
        symbol: string,
        range?: MarketRange,
        signal?: AbortSignal,
      ) => Promise<CorporateEventsResult>;
    }).getCorporateEvents;
    if (!getEvents) {
      return {
        status: 'unavailable',
        events: [],
        source: `${this.id} provider does not provide corporate events`,
      };
    }
    return (await this.request(
      identity,
      () => getEvents.call(this.provider, identity.symbol, range),
      signal,
    )) as CorporateEventsResult;
  }

  async getOlderBars(symbol: string, timeframe: Timeframe, current: BarResult, signal?: AbortSignal): Promise<BarResult> {
    if (!this.provider.getOlderBars) return current;
    return usableBarResult(await this.provider.getOlderBars(symbol, timeframe, current, signal), symbol, timeframe);
  }

  private async request(
    identity: CacheIdentity,
    load: () => Promise<CacheValue>,
    signal?: AbortSignal,
    reload = false,
  ): Promise<CacheValue> {
    const context = this.ensureContext();
    let cached: MarketCacheEntry | undefined;
    try {
      if (!reload) cached = await this.read(identity, context);
    } catch (error) {
      if (error instanceof MarketCacheCorruptionError) throw error;
    }
    signal?.throwIfAborted();
    this.assertContext(context);
    const now = this.now();
    if (cached && cached.expiresAt > now) return labelValue(cached.value, 'cached');

    let pending = this.inFlight.get(identity.key);
    if (!pending) {
      const revision = this.revisions.get(identity.symbol) ?? 0;
      pending = (async () => {
        const raw = await load();
        this.assertContext(context);
        validateValue(identity.kind, raw, identity.symbol, identity.timeframe);
        const prior = cached?.value;
        const fresh = labelValue(identity.timeframe === '5m' && 'bars' in raw && prior && 'bars' in prior
          ? carryYahooVolumeBound(identity.symbol, raw, prior) : raw, 'fresh');
        try {
          if ((this.revisions.get(identity.symbol) ?? 0) === revision) await this.write(identity, fresh, context);
        } catch {
          // The market cache is disposable; a cache quota/private-mode failure
          // must not hide a successful provider response.
        }
        return fresh;
      })();
      this.inFlight.set(identity.key, pending);
      void pending.finally(() => {
        if (this.inFlight.get(identity.key) === pending) this.inFlight.delete(identity.key);
      }).catch(() => undefined);
    }

    try {
      const value = await pending;
      signal?.throwIfAborted();
      this.assertContext(context);
      return clone(value);
    } catch (error) {
      signal?.throwIfAborted();
      this.assertContext(context);
      if (isAbortError(error) || !isUnavailable(error)) throw error;
      if (!cached) throw error;
      return labelValue(cached.value, 'stale');
    }
  }

  private async read(identity: CacheIdentity, context: string): Promise<MarketCacheEntry | undefined> {
    const db = await this.database(context);
    this.assertContext(context);
    const entry = db ? await db.get('entries', identity.key) : this.memory.get(identity.key);
    this.assertContext(context);
    if (!entry) return undefined;
    assertIdentity(entry, identity);
    if (incompleteArchive(entry.value)) return undefined;
    return clone(entry);
  }

  private async write(identity: CacheIdentity, value: CacheValue, context: string): Promise<void> {
    if (incompleteArchive(value)) return;
    const db = await this.database(context);
    this.assertContext(context);
    const createdAt = this.now();
    const entry: MarketCacheEntry = {
      ...identity,
      createdAt,
      expiresAt: createdAt + this.ttlMs,
      value: clone(value),
    };
    if (!db) {
      this.memory.set(identity.key, entry);
      const entries = [...this.memory.values()].filter(e => (e.kind === 'document') === (identity.kind === 'document')).sort((a, b) => b.createdAt - a.createdAt);
      for (const expired of entries.slice(this.maxEntries)) this.memory.delete(expired.key);
      return;
    }
    const tx = db.transaction('entries', 'readwrite');
    await tx.store.put(entry);
    // Both the watchlist and the chart wait for each archive write. The total
    // count bounds either bucket; don't clone every cached year to prove it fits.
    if (await tx.store.count() > this.maxEntries) {
      const entries = (await tx.store.getAll()).filter(e => (e.kind === 'document') === (identity.kind === 'document'));
      entries.sort((a, b) => b.createdAt - a.createdAt);
      for (const expired of entries.slice(this.maxEntries)) await tx.store.delete(expired.key);
    }
    await tx.done;
  }

  /** Short-lived public archive year readers release their connection after a complete request. */
  async close(): Promise<void> {
    const db = this.dbPromise;
    this.dbPromise = undefined;
    (await db)?.close();
  }

  private database(context: string): Promise<IDBPDatabase<MarketCacheSchema> | null> {
    this.assertContext(context);
    const name = persistentDatabaseName(this.dbName);
    if (!name) return Promise.resolve(null);
    this.dbPromise ??= createDatabase(name);
    return this.dbPromise;
  }

  private ensureContext() {
    const context = getStorageContextKey();
    if (context !== this.context) {
      const old = this.dbPromise;
      this.dbPromise = undefined;
      void old?.then((db) => db.close()).catch(() => undefined);
      this.memory.clear();
      this.inFlight.clear();
      this.revisions.clear();
      this.context = context;
    }
    return context;
  }

  private assertContext(context: string) {
    if (context !== getStorageContextKey()) throw new DOMException(STORAGE_SCOPE_CHANGED, 'AbortError');
  }
}

const STORAGE_SCOPE_CHANGED = 'Account storage context changed';
/** A read that started under a different account scope was refused; the caller may read again. */
export function isStorageScopeChange(error: unknown): boolean {
  const value = error as { name?: unknown; message?: unknown } | null;
  return !!value && value.name === 'AbortError' && value.message === STORAGE_SCOPE_CHANGED;
}
