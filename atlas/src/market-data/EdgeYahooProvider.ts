import { fugleVolumeEvidence, isTwForecastSymbol, isTurnoverIndex, isForecastSymbol, yahooVolumeEvidence } from './volumeForecastFeed';
import { usGridMinutes, usGridStart } from './usIntradayGrid';
import { annotateRealtime, supportsTwIndexRealtime, supportsTwRealtime, realtimeMeta } from './twRealtime';
import { indexZone } from './foreignIndex';
import {
  filterBarsByRange,
  getMarketProfile,
  normalizeMarketRange,
  normalizeSymbol,
  type BarResult,
  type CorporateEventsResult,
  type MarketDataProvider,
  type MarketRange,
  type Quote,
  type Timeframe,
} from './MarketDataProvider';
import { MarketDataUnavailableError, MarketSymbolNotFoundError } from './ProviderErrors';
import { isYahooTimeframe, twVolumeCapability, yahooIntervals, type YahooTimeframe } from './YahooIntervals';
import {
  normalizeYahooCalendarResponse,
  normalizeYahooEvents,
  normalizeYahooResponse,
  normalizeYahooHourlyResponse,
  YAHOO_SOURCE,
} from './YahooNormalizer';
import { EDGE_YAHOO_SOURCE } from './YahooSource';
import { marketCalendar } from './MarketCalendar';
import { isIndexSymbol, SESSION_CLOSE_SOURCE_QUALIFIER, US_SYMBOL_REGEX } from './MarketProfile';
import { isMarketLoginRequired, isMarketQuotaError, marketProxyAccess, type MarketProxyAccess } from './marketProxyAccess';

/** User-facing provenance of every result served through the Supabase `market-chart` function. */
export { EDGE_YAHOO_SOURCE } from './YahooSource';

export class VolumeAccessUnavailable extends Error {
  /** An invalid grant receipt still fails closed, but is not proof that the account lacks the grant. */
  constructor(readonly confirmed = false) { super('未取得此帳號的富果整股 5 分 K，不以 Yahoo 或日 K 代算。'); }
}

export const EDGE_PROXY_NOT_CONFIGURED =
  '尚未設定行情代理網址（VITE_MARKET_PROXY_URL），無法載入 Yahoo 延遲行情。';

export function edgeUnavailableMessage(symbol: string): string {
  return `暫時無法取得 ${symbol} 行情，請稍後再試`;
}

/** `VITE_MARKET_PROXY_URL` at build time; empty when unset (the provider then reports a clear error). */
export function defaultMarketProxyUrl(): string {
  const value = import.meta.env?.VITE_MARKET_PROXY_URL;
  return typeof value === 'string' ? value.trim() : '';
}

export interface EdgeYahooProviderOptions {
  /** Defaults to the global `fetch`. */
  fetcher?: typeof fetch;
  /** Milliseconds clock (tests). */
  now?: () => number;
  /** Per request timeout; default 15 s. */
  timeoutMs?: number;
  /** In-memory raw response lifetime for 5m–1H; default 60 s (matches the function's max-age). */
  intradayTtlMs?: number;
  /** In-memory raw response lifetime for 1D/1W/1M; default 5 min. */
  dailyTtlMs?: number;
  /** Raw responses kept in memory (oldest evicted first); default 24. */
  maxEntries?: number;
  /** Login/quota gate; default the site-wide `marketProxyAccess`. */
  access?: MarketProxyAccess;
}

interface RawEntry {
  raw: unknown;
  /** Unix seconds when the payload arrived; used as the normalizer's retrieval time. */
  retrievedAt: number;
  fetchedAtMs: number;
}

interface InFlight {
  promise: Promise<RawEntry>;
  controller: AbortController;
  waiters: number;
}

type CalendarResult = BarResult & {
  normalization?: { currentPeriod?: { timeframe: '1W' | '1M'; periodStart: number } };
};

function abortError(signal: AbortSignal): unknown {
  return signal.reason ?? new DOMException('Aborted', 'AbortError');
}

function isAbort(error: unknown): boolean {
  return typeof error === 'object' && error !== null && (error as { name?: unknown }).name === 'AbortError';
}

function relabel(source: string): string {
  return source.startsWith(YAHOO_SOURCE) ? `${EDGE_YAHOO_SOURCE}${source.slice(YAHOO_SOURCE.length)}` : source;
}

/**
 * Preserve the reported currency for supported overseas benchmarks. Other legacy caret symbols retain
 * the dataset's US profile convention; ordinary stocks and TW indices must pass strict validation.
 */
export function alignIndexCurrency(raw: unknown, symbol: string): unknown {
  const market = getMarketProfile(symbol);
  if (indexZone(symbol) || !isIndexSymbol(symbol) || market.market !== 'US') return raw;
  const meta = (raw as { chart?: { result?: { meta?: { currency?: unknown } }[] | null } })?.chart?.result?.[0]?.meta;
  if (!meta || meta.currency === undefined || meta.currency === market.currency) return raw;
  const copy = structuredClone(raw) as { chart: { result: { meta: { currency?: unknown } }[] } };
  copy.chart.result[0]!.meta.currency = market.currency;
  return copy;
}

function periodSource(source: string, result: CalendarResult, bars: BarResult['bars']): string {
  const period = result.normalization?.currentPeriod;
  return period && bars.some((bar) => bar.time === period.periodStart)
    ? `${source} · ${period.timeframe === '1W' ? '本週' : '本月'} K由日 K彙總`
    : source;
}

/**
 * Live, delayed Yahoo chart data through the Supabase Edge Function `market-chart`
 * (supabase/functions/market-chart). The function returns Yahoo's raw chart JSON; this class
 * normalizes it with the same pure functions as the local backend and the snapshot collector,
 * including the verified current-week/month rebuild from daily OHLCV for 1W/1M.
 */
export class EdgeYahooProvider implements MarketDataProvider {
  readonly id = 'edge-yahoo';
  readonly cacheVersion = 'edge-yahoo-v1:us-5m-quote-v1';
  readonly supportedTimeframes = ['5m', '15m', '30m', '1H', '1D', '1W', '1M'] as const;
  readonly capabilities = { corporateEvents: 'available' } as const;
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private readonly timeoutMs: number;
  private readonly intradayTtlMs: number;
  private readonly dailyTtlMs: number;
  private readonly maxEntries: number;
  private readonly access: MarketProxyAccess;
  private readonly recent = new Map<string, RawEntry>();
  private readonly inFlight = new Map<string, InFlight>();
  private readonly revisions = new Map<string, number>();
  readonly proxyUrl: string;

  constructor(proxyUrl: string = defaultMarketProxyUrl(), options: EdgeYahooProviderOptions = {}) {
    this.proxyUrl = proxyUrl.trim();
    this.fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    this.now = options.now ?? Date.now;
    this.timeoutMs = options.timeoutMs ?? 15000;
    this.intradayTtlMs = options.intradayTtlMs ?? 60_000;
    this.dailyTtlMs = options.dailyTtlMs ?? 300_000;
    this.maxEntries = options.maxEntries ?? 24;
    this.access = options.access ?? marketProxyAccess;
  }

  /** False when no proxy URL was configured at build time. */
  get configured(): boolean {
    return this.proxyUrl.length > 0;
  }

  /** Isolated request cache so an older in-flight download cannot satisfy a manual refresh. */
  async refreshBars(symbol: string, timeframe: Timeframe, signal?: AbortSignal): Promise<BarResult> {
    const normalized = normalizeSymbol(symbol);
    const revision = (this.revisions.get(normalized) ?? 0) + 1;
    this.revisions.set(normalized, revision);
    for (const key of this.inFlight.keys()) if (key.startsWith(`${normalized}|`)) this.inFlight.delete(key);
    const fresh = new EdgeYahooProvider(this.proxyUrl, {
      now: this.now,
      timeoutMs: this.timeoutMs,
      access: this.access,
      fetcher: (input, init) => {
        const url = new URL(String(input));
        url.searchParams.set('_refresh', crypto.randomUUID());
        return this.fetcher(url.href, { ...init, cache: 'no-store' });
      },
    });
    const result = await fresh.getBars(normalized, timeframe, undefined, signal);
    signal?.throwIfAborted();
    if (this.revisions.get(normalized) === revision) {
      for (const [key, entry] of fresh.recent) this.recent.set(key, entry);
      while (this.recent.size > this.maxEntries) this.recent.delete(this.recent.keys().next().value!);
    }
    return result;
  }

  /** The exact function URL requested for a symbol/timeframe (exported for diagnostics and tests). */
  requestUrl(symbol: string, timeframe: YahooTimeframe): string {
    const { interval, range } = yahooIntervals[timeframe];
    const separator = this.proxyUrl.includes('?') ? '&' : '?';
    const capability = twVolumeCapability(symbol, timeframe);
    return `${this.proxyUrl}${separator}symbol=${encodeURIComponent(symbol)}&interval=${interval}&range=${range}&events=${timeframe === '1D' ? 1 : 0}${capability ? '&' + capability : ''}`;
  }

  async getBars(symbol: string, timeframe: Timeframe, range?: MarketRange, signal?: AbortSignal): Promise<BarResult> {
    signal?.throwIfAborted();
    const normalizedSymbol = normalizeSymbol(symbol);
    const normalizedRange = normalizeMarketRange(range);
    if (!isYahooTimeframe(timeframe)) throw new Error(`${timeframe} 週期無法透過 Yahoo 取得`);
    this.assertConfigured();
    const result: CalendarResult = timeframe === '1W' || timeframe === '1M'
      ? await this.calendarBars(normalizedSymbol, timeframe, signal)
      : await this.nativeBars(normalizedSymbol, timeframe, signal);
    const bars = filterBarsByRange(result.bars, normalizedRange);
    if (!bars.length) throw new MarketDataUnavailableError(`${normalizedSymbol} 在此區間沒有行情資料`);
    const sessionCloseObservations = result.sessionCloseObservations?.filter((time) => bars.some((bar) => bar.time === time));
    let source = relabel(result.source);
    if (result.sessionCloseObservations?.length && !sessionCloseObservations?.length) {
      source = source.replace(` · ${SESSION_CLOSE_SOURCE_QUALIFIER}`, '');
    }
    const { intradayQuoteObservation, ...barData } = result;
    const lastTime = bars.at(-1)!.time;
    return {
      ...barData,
      bars,
      ...(intradayQuoteObservation && lastTime === usGridStart(intradayQuoteObservation.time, timeframe)
        ? { intradayQuoteObservation } : {}),
      ...(result.sessionCloseObservations !== undefined ? { sessionCloseObservations } : {}),
      ...(result.quote ? { quote: { ...result.quote, source: relabel(result.quote.source ?? YAHOO_SOURCE) } } : {}),
      market: result.market ?? getMarketProfile(normalizedSymbol),
      source: periodSource(source, result, bars),
      latestBarAt: bars.at(-1)!.time,
    };
  }

  private indexDenial?: { account:string; until:number };
  private readonly indexListeners = new Set<() => void>();
  onTwIndexDenied(listener: () => void) {
    this.indexListeners.add(listener);
    return () => { this.indexListeners.delete(listener); };
  }
  private deniedIndex() {
    const denial = this.indexDenial;
    return !!denial && denial.account === this.access.accountScope() && this.now() < denial.until;
  }
  private denyIndex(token:string) {
    const account = this.access.accountScope();
    if (!account || token !== this.access.token() || this.deniedIndex()) return;
    this.indexDenial = { account, until:this.now()+180_000 };
    for (const listener of this.indexListeners) listener();
  }

  /** No positive grant or private chart cache. Only confirmed index refusals back off. */
  async getTwChartBars(symbol: string, tf: Timeframe, signal: AbortSignal): Promise<BarResult> {
    const normalized = normalizeSymbol(symbol);
    if (!(supportsTwRealtime(normalized, tf) || supportsTwIndexRealtime(normalized, tf)) || !isYahooTimeframe(tf)) throw new Error('即時台股不支援此商品或週期');
    this.assertConfigured();
    const token = await this.access.authorize();
    signal.throwIfAborted();
    const index = isTurnoverIndex(normalized);
    const denied = index && this.deniedIndex();
    if (denied && normalized === '^TWOII') throw new VolumeAccessUnavailable(true);
    const entry = await this.download(normalized, tf, signal, false, !denied).catch(error => {
      signal.throwIfAborted();
      if (denied) throw error;
      if (index && error instanceof VolumeAccessUnavailable && error.confirmed) this.denyIndex(token);
      if (normalized !== '^TWII' || token !== this.access.token() || isMarketLoginRequired(error) || isMarketQuotaError(error)) throw error;
      // Keep public delayed prices available without caching a private read or reusing its quantities.
      return this.download(normalized, tf, signal);
    });
    signal.throwIfAborted();
    if (token !== this.access.token()) throw new DOMException('Account changed', 'AbortError');
    const source = realtimeMeta(entry.raw)?.atlasRealtime;
    if (index && this.deniedIndex() && (source === 'fugle' || source === 'fugle-history'))
      throw new VolumeAccessUnavailable(true);
    return this.validated(normalized, () => annotateRealtime(
      normalizeYahooResponse(entry.raw, entry.retrievedAt, tf, normalized), entry.raw, normalized, tf));
  }

  /** Authenticated, per-view reads, isolated from HTTP/shared chart/IndexedDB caches. */
  private async volumePayload(url: string, signal: AbortSignal, profileSymbol?: string) {
    this.assertConfigured();
    const token = await this.access.authorize();
    const index = !!profileSymbol && isTurnoverIndex(profileSymbol);
    if (index && this.deniedIndex()) throw new VolumeAccessUnavailable(true);
    const assertScope = () => {
      signal.throwIfAborted();
      if (token !== this.access.token()) throw new DOMException('Account changed','AbortError');
    };
    assertScope();
    const response = await this.access.fetch(this.fetcher, url, { headers: { Accept:'application/json' }, cache:'no-store',
      signal:AbortSignal.any([signal, AbortSignal.timeout(this.timeoutMs)]) });
    assertScope();
    if (response.status === 403) {
      // Only the private profile handler's refusal is evidence of a missing grant. A generic
      // gateway/origin denial or a stale account response must not activate the legacy ratio.
      const body: unknown = profileSymbol && await response.json().catch(() => null);
      assertScope();
      const confirmed = !!body && typeof body === 'object' && 'status' in body && body.status === 'unavailable';
      if (confirmed && index) this.denyIndex(token);
      throw new VolumeAccessUnavailable(confirmed);
    }
    if (!response.ok) throw new Error('量能來源暫不可用。');
    const payload: unknown = await response.json();
    assertScope();
    if (profileSymbol && payload && typeof payload === 'object' && 'version' in payload && payload.version === 1
      && 'symbol' in payload && payload.symbol === profileSymbol && 'authorized' in payload && payload.authorized === false) {
      if (index) this.denyIndex(token);
      throw new VolumeAccessUnavailable(true);
    }
    if (index && this.deniedIndex()) throw new VolumeAccessUnavailable(true);
    return payload;
  }

  async getTwVolumeEvidence(symbol: string, signal: AbortSignal) {
    if (!isTwForecastSymbol(symbol) && !isTurnoverIndex(symbol)) throw new Error('非支援的台股普通股。');
    const url = new URL(this.proxyUrl);
    url.searchParams.set('volumeProfile', isTurnoverIndex(symbol) ? 'fugle-index-5m-v1' : 'fugle-5m-v1');
    url.searchParams.set('symbol',symbol);
    const raw = await this.volumePayload(url.href,signal,symbol);
    const packet = fugleVolumeEvidence(raw,symbol,Math.floor(this.now()/1000));
    if (!packet) throw new Error('未取得可驗證的富果整股 5 分 K，未混用 Yahoo 或日 K。');
    return packet;
  }

  /** Fresh grant only, no vendor candles/quotes. An open post-close panel must not outlive a grant. */
  async verifyTwVolumeAccess(symbol: string, signal: AbortSignal): Promise<void> {
    if (!isTwForecastSymbol(symbol) && !isTurnoverIndex(symbol)) throw new VolumeAccessUnavailable();
    const url = new URL(this.proxyUrl);
    url.searchParams.set('volumeProfile', isTurnoverIndex(symbol) ? 'fugle-index-5m-v1' : 'fugle-5m-v1');
    url.searchParams.set('symbol', symbol);
    url.searchParams.set('accessOnly', '1');
    const raw = await this.volumePayload(url.href, signal, symbol);
    if (!raw || typeof raw !== 'object' || !('authorized' in raw) || raw.authorized !== true ||
      !('version' in raw) || raw.version !== 1 || !('symbol' in raw) || raw.symbol !== symbol)
      throw new VolumeAccessUnavailable();
  }

  async getUsVolumeHistory(symbol: string, signal: AbortSignal) {
    if (!isForecastSymbol(symbol) || isTwForecastSymbol(symbol)) return null;
    const url = this.requestUrl(symbol,'5m') + '&volumeLookback=us-v1';
    const raw = await this.volumePayload(url,signal);
    return yahooVolumeEvidence(normalizeYahooResponse(raw,Math.floor(this.now()/1000),'5m',symbol),symbol);
  }

  async getQuote(symbol: string, signal?: AbortSignal): Promise<Quote> {
    const normalizedSymbol = normalizeSymbol(symbol);
    const result = await this.getBars(normalizedSymbol, '1D', undefined, signal);
    if (result.quote) return { ...result.quote, market: result.market, cacheStatus: result.cacheStatus };
    const latest = result.bars.at(-1),
      previous = result.bars.at(-2);
    if (!latest || !previous || previous.close <= 0) throw new MarketDataUnavailableError(edgeUnavailableMessage(normalizedSymbol));
    return {
      symbol: normalizedSymbol,
      price: latest.close,
      change: latest.close - previous.close,
      changePercent: (latest.close / previous.close - 1) * 100,
      asOf: latest.time,
      source: result.source,
      dataState: 'delayed',
      retrievedAt: result.asOf,
      cacheStatus: result.cacheStatus ?? 'fresh',
      market: result.market ?? getMarketProfile(normalizedSymbol),
    };
  }

  async getCorporateEvents(symbol: string, range?: MarketRange, signal?: AbortSignal): Promise<CorporateEventsResult> {
    signal?.throwIfAborted();
    const normalizedSymbol = normalizeSymbol(symbol);
    const normalizedRange = normalizeMarketRange(range);
    this.assertConfigured();
    const { entry } = await this.fetchRaw(normalizedSymbol, '1D', signal);
    const result = this.validated(normalizedSymbol, () => normalizeYahooEvents(entry.raw, normalizedSymbol, entry.retrievedAt));
    if (result.status !== 'available') return result;
    return {
      ...result,
      source: relabel(result.source),
      events: result.events
        .filter((event) =>
          (normalizedRange?.from === undefined || event.time >= normalizedRange.from) &&
          (normalizedRange?.to === undefined || event.time <= normalizedRange.to))
        .map((event) => ({ ...event, source: relabel(event.source) })),
    };
  }

  private assertConfigured(): void {
    if (!this.configured) throw new MarketDataUnavailableError(EDGE_PROXY_NOT_CONFIGURED);
  }

  /** Native older periods only: the archive already supplies the daily rebuild. */
  async getArchiveHistory(symbol: string, timeframe: '1W' | '1M', signal?: AbortSignal): Promise<BarResult> {
    this.assertConfigured();
    const { entry } = await this.fetchRaw(normalizeSymbol(symbol), timeframe, signal, false, timeframe === '1M');
    return this.validated(symbol, () => normalizeYahooResponse(entry.raw, entry.retrievedAt, timeframe, symbol));
  }

  /** Background events use a small ten-year monthly payload, never a five-year daily download. */
  async getArchiveEvents(symbol: string, signal?: AbortSignal): Promise<CorporateEventsResult> {
    this.assertConfigured();
    const { entry } = await this.fetchRaw(normalizeSymbol(symbol), '1M', signal, false, true);
    const result = this.validated(symbol, () => normalizeYahooEvents(entry.raw, symbol, entry.retrievedAt));
    if (result.status !== 'available') return result;
    return { ...result, source: relabel(result.source), events: result.events.map(event => ({ ...event, source: relabel(event.source) })) };
  }

  private async nativeBars(symbol: string, timeframe: Exclude<YahooTimeframe, '1W' | '1M'>, signal?: AbortSignal): Promise<BarResult> {
    const { entry } = await this.fetchRaw(symbol, timeframe, signal);
    const token = this.access.token();
    // The app starts its calendar read independently. A faster raw-cache hit must not
    // turn a known historical half-day into a guess; do not start a new request here.
    if (usGridMinutes(timeframe) && US_SYMBOL_REGEX.test(symbol) && getMarketProfile(symbol).market === 'US' && marketCalendar.pendingRead)
      await marketCalendar.pendingRead;
    signal?.throwIfAborted();
    if (timeframe === '1H') {
      try {
        const result = await normalizeYahooHourlyResponse(entry.raw, entry.retrievedAt, symbol,
          async () => (await this.fetchRaw(symbol, '30m', signal)).entry.raw);
        signal?.throwIfAborted();
        if (token !== this.access.token()) throw new DOMException('Account changed', 'AbortError');
        return result;
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') throw err;
        return this.validated(symbol, () => { throw err; });
      }
    }
    return this.validated(symbol, () => normalizeYahooResponse(entry.raw, entry.retrievedAt, timeframe, symbol));
  }

  /** Same rule as scripts/refresh-market.ts: native aggregates, current period rebuilt from verified daily rows. */
  private async calendarBars(symbol: string, timeframe: '1W' | '1M', signal?: AbortSignal): Promise<BarResult> {
    const [native, daily] = await Promise.all([
      this.fetchRaw(symbol, timeframe, signal),
      this.fetchRaw(symbol, '1D', signal),
    ]);
    const attempt = (dailyEntry: RawEntry) =>
      normalizeYahooCalendarResponse(
        native.entry.raw,
        dailyEntry.raw,
        Math.max(native.entry.retrievedAt, dailyEntry.retrievedAt),
        timeframe,
        symbol,
      );
    try {
      return attempt(daily.entry);
    } catch {
      // A cached daily payload can be older than a fresh native one; retry once with fresh daily data.
      if (daily.cached) {
        try {
          const fresh = await this.fetchRaw(symbol, '1D', signal, true);
          return attempt(fresh.entry);
        } catch (error) {
          if (isAbort(error) || error instanceof MarketDataUnavailableError) throw error;
        }
      }
    }
    // Native Yahoo aggregates remain valid history; only the current bar lacks daily verification.
    const fallback = this.validated(symbol, () => normalizeYahooResponse(native.entry.raw, native.entry.retrievedAt, timeframe, symbol));
    return { ...fallback, source: `${fallback.source} · ${timeframe === '1W' ? '本週' : '本月'} K 未經日 K 校驗` };
  }

  private validated<T>(symbol: string, normalize: () => T): T {
    try {
      return normalize();
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      throw new Error(`${symbol} 行情資料未通過驗證（${detail}）`, { cause: error });
    }
  }

  private ttl(timeframe: YahooTimeframe): number {
    return ['1D', '1W', '1M'].includes(timeframe) ? this.dailyTtlMs : this.intradayTtlMs;
  }

  /** Short in-memory cache + in-flight dedupe; the shared request is aborted only when every waiter left. */
  private async fetchRaw(
    symbol: string,
    timeframe: YahooTimeframe,
    signal?: AbortSignal,
    fresh = false,
    includeEvents = false,
  ): Promise<{ entry: RawEntry; cached: boolean }> {
    signal?.throwIfAborted();
    const key = `${symbol}|${timeframe}${includeEvents ? '|events' : ''}`;
    const cached = this.recent.get(key);
    if (!fresh && cached && this.now() - cached.fetchedAtMs < this.ttl(timeframe)) return { entry: cached, cached: true };
    let flight = this.inFlight.get(key);
    if (!flight || fresh) {
      const controller = new AbortController();
      const revision = this.revisions.get(symbol) ?? 0;
      const created: InFlight = {
        controller,
        waiters: 0,
        promise: this.download(symbol, timeframe, controller.signal, includeEvents).then((entry) => {
          if ((this.revisions.get(symbol) ?? 0) !== revision) return entry;
          this.recent.delete(key);
          this.recent.set(key, entry);
          while (this.recent.size > this.maxEntries) this.recent.delete(this.recent.keys().next().value!);
          return entry;
        }),
      };
      void created.promise
        .finally(() => {
          if (this.inFlight.get(key) === created) this.inFlight.delete(key);
        })
        .catch(() => undefined);
      this.inFlight.set(key, created);
      flight = created;
    }
    const entry = await this.wait(key, flight, signal);
    return { entry, cached: false };
  }

  private wait(key: string, flight: InFlight, signal?: AbortSignal): Promise<RawEntry> {
    flight.waiters++;
    return new Promise<RawEntry>((resolve, reject) => {
      let settled = false;
      const onAbort = () => {
        if (settled) return;
        settled = true;
        flight.waiters--;
        if (flight.waiters === 0) {
          if (this.inFlight.get(key) === flight) this.inFlight.delete(key);
          flight.controller.abort();
        }
        reject(abortError(signal!));
      };
      signal?.addEventListener('abort', onAbort, { once: true });
      flight.promise.then(
        (value) => {
          if (settled) return;
          settled = true;
          flight.waiters--;
          signal?.removeEventListener('abort', onAbort);
          resolve(value);
        },
        (error: unknown) => {
          if (settled) return;
          settled = true;
          flight.waiters--;
          signal?.removeEventListener('abort', onAbort);
          reject(error);
        },
      );
    });
  }

  private async download(symbol: string, timeframe: YahooTimeframe, signal: AbortSignal, includeEvents = false, realtime = false): Promise<RawEntry> {
    // Signed out / over quota fails here, before the timeout starts and without any request.
    if (!this.access.canRequest()) {
      await this.access.authorize();
      signal.throwIfAborted();
    }
    const controller = new AbortController();
    const forward = () => controller.abort(abortError(signal));
    signal.addEventListener('abort', forward, { once: true });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort(new DOMException('Timed out', 'TimeoutError'));
    }, this.timeoutMs);
    try {
      let response: Response;
      try {
        const url = this.requestUrl(symbol, timeframe);
        const eventUrl = includeEvents ? url.replace(/([?&])events=0(?=&|$)/, '$1events=1') : url;
        response = await this.access.fetch(this.fetcher, realtime ? eventUrl + '&twRealtime=fugle-v1' : eventUrl, {
          ...(realtime ? { cache: 'no-store' } : {}),
          signal: controller.signal,
          headers: { Accept: 'application/json' },
        });
      } catch (error) {
        if (signal.aborted && !timedOut) throw abortError(signal);
        // Signed out or over quota: nothing more to try, and nothing to report as a network failure.
        if (isMarketLoginRequired(error) || isMarketQuotaError(error)) throw error;
        throw new MarketDataUnavailableError(timedOut ? `${symbol} 行情來源回應逾時` : `${symbol} 無法連線至行情來源`, { cause: error });
      }
      if (!response.ok) {
        if (response.status === 404) {
          const detail = await response.json().catch(() => null) as { error?: { code?: string } } | null;
          if (timeframe === '1D' && detail?.error?.code === 'not_found') throw new MarketSymbolNotFoundError(symbol);
          if (detail?.error?.code === 'not_found') throw new Error(`來源未提供 ${symbol} 的這個週期，可改看日 K`);
          throw new MarketDataUnavailableError(`${symbol} 行情服務暫時無法使用（HTTP 404）`);
        }
        if (response.status === 400) throw new Error(`${symbol} 不是行情代理接受的代號或週期`);
        if (response.status === 403 && realtime && isTurnoverIndex(symbol)) {
          const body = await response.json().catch(() => null);
          throw new VolumeAccessUnavailable(body?.status === 'unavailable');
        }
        if (response.status === 403) throw new Error('行情代理拒絕此網站來源，請檢查 Edge Function 的允許來源設定');
        throw new MarketDataUnavailableError(`${symbol} 行情服務暫時無法使用（HTTP ${response.status}）`);
      }
      let raw: unknown;
      try {
        raw = await response.json();
      } catch (error) {
        if (signal.aborted && !timedOut) throw abortError(signal);
        throw new MarketDataUnavailableError(`${symbol} 行情來源回傳無效 JSON`, { cause: error });
      }
      const provenance = realtimeMeta(raw)?.atlasRealtime;
      if (!realtime && (provenance === 'fugle' || provenance === 'fugle-history'))
        throw new MarketDataUnavailableError('行情來源回傳了未要求的即時資料');
      const fetchedAtMs = this.now();
      return { raw: alignIndexCurrency(raw, symbol), retrievedAt: fetchedAtMs / 1000, fetchedAtMs };
    } finally {
      clearTimeout(timer);
      signal.removeEventListener('abort', forward);
    }
  }
}
