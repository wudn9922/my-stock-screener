import type { Bar, BarResult, Quote } from './MarketDataProvider';
import { normalizeSymbol } from './MarketDataProvider';
import { atTaiwanClose, taiwanCloseDue } from './stockClosingQuote';
import { calendarDate, calendarPeriodStart, getMarketProfile, marketDateTime, type MarketProfile } from './MarketProfile';
import { normalizeYahooResponse, TWSE_MIS_SOURCE, YAHOO_SOURCE } from './YahooNormalizer';
import { defaultMarketProxyUrl, EDGE_YAHOO_SOURCE } from './EdgeYahooProvider';
import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone, type IndexObservation } from './foreignIndex';
import { worldAssetFor } from './worldAssets';
import { calendarSessionOpen, marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { isMarketLoginRequired, isMarketQuotaError, marketProxyAccess, type MarketProxyAccess } from './marketProxyAccess';

// WebKit can reject a fetch from a departing document before pagehide. Keep the
// old signal aborted after BFCache restoration so pending work cannot resume it.
const pageLifetime = typeof window === 'undefined' ? undefined : { current: new AbortController() };
if (pageLifetime) {
  const lifetime = pageLifetime;
  const leave = () => lifetime.current.abort();
  window.addEventListener('beforeunload', leave);
  window.addEventListener('pagehide', leave);
  window.addEventListener('pageshow', () => {
    if (lifetime.current.signal.aborted) lifetime.current = new AbortController();
  });
}

/**
 * Live refresh of the stocks on screen: one batched `market-chart?quotes=` request returns the last
 * month of daily rows for up to MAX_BATCH symbols. Symbols are fetched as soon as something
 * subscribes (opening a page always shows a fresh price), then once a minute while their market is
 * in session and the page is visible. Rate limiting or a failed request doubles the interval up to
 * five minutes; a success restores it. Nothing is requested while signed out or while a 429 from the
 * function is in force (marketProxyAccess); signing in or the quota reopening starts it again.
 */
export interface LiveDaily {
  /** UI hint only; private rows require a fresh server-side access check. */
  listedFlow?: true;
  /** Official TPEx closes are session publications, not trade timestamps. */
  officialTpexCloseDay?: string;
  /** A regular Taiwan stock print and its full same-session range, attested together. */
  taiwanRange?: { asOf: number; bar: Bar };
  symbol: string;
  /** Validated daily rows (about one month), oldest first. */
  bars: readonly Bar[];
  missingVolumeAt?: number[];
  nativeDailyVolumeReceipt?: BarResult['nativeDailyVolumeReceipt'];
  healedDailyCloseAt?: number;
  quote?: Quote;
  /** Unrepaired Yahoo regular print matching a unique native, same-venue daily close. */
  asiaCashDaily?: { market: 'JP' | 'KR' | 'HK'; day: string; time: number; price: number };
  /** Native Sydney proof remains available when the previous complete candle is absent. */
  sydneyObservation?: IndexObservation;
  /** Unix seconds the batch was received. */
  retrievedAt: number;
  /** Provenance of the recent daily rows (may differ from a retained Yahoo close). */
  source?: string;
}

export type LiveListener = (value: LiveDaily) => void;
export interface LiveSubscriptionOptions {
  onError?: () => void;
  /** Chart entry may reuse a recent batch, but asks now if the retained quote is older. */
  freshOnSubscribe?: boolean;
  /** Only the open Taiwan stock chart waits for the auction after the regular polling window. */
  awaitTaiwanClose?: boolean;
  /** Minimum source refresh interval; the shortest active subscriber wins for this symbol. */
  minIntervalMs?: number;
}

export const LIVE_INTERVAL_MS = 60_000;
const ASIA_CASH = { '^N225': ['JP', 'JPY'], '^KS11': ['KR', 'KRW'], '^HSI': ['HK', 'HKD'] } as const;
function asianCashVenue(symbol: string) {
  return Object.hasOwn(ASIA_CASH, symbol) ? ASIA_CASH[symbol as keyof typeof ASIA_CASH] : undefined;
}
/** These cash indices trade on their own venue clocks, not their US storage profile. */
function liveCalendarOpen(calendar: MarketCalendarStore, symbol: string, nowMs: number) {
  const venue = symbol === '^AXJO' ? 'AU' : asianCashVenue(symbol)?.[0];
  if (!venue) return calendarSessionOpen(calendar, getMarketProfile(symbol), nowMs);
  const day = foreignIndexPrintDate(symbol, { asOf: nowMs / 1000 });
  const session = day ? calendar.sessionForDate(venue, day) : undefined;
  return !!session && nowMs >= session.open * 1000 && nowMs < (session.close + 1800) * 1000;
}

export const LIVE_MAX_INTERVAL_MS = 300_000;
/** Matches MAX_QUOTE_SYMBOLS in supabase/functions/market-chart/validate.ts. */
export const MAX_BATCH = 40;
/** A new subscriber reuses a fetch younger than this instead of asking again. */
const FRESH_MS = 20_000;
/** Minutes after the close that still poll, so the final print replaces the last intraday one. */
const CLOSE_GRACE_MINUTES = 15;

const weekdayFormatters = new Map<string, Intl.DateTimeFormat>();
/** Published sessions include holidays/early closes; unavailable calendars retain the old rules. */
export function inRegularSession(profile: MarketProfile, nowMs: number, graceMinutes = CLOSE_GRACE_MINUTES): boolean {
  const known = calendarSessionOpen(marketCalendar, profile, nowMs, graceMinutes);
  if (known !== undefined) return known;
  let format = weekdayFormatters.get(profile.timezone);
  if (!format) {
    format = new Intl.DateTimeFormat('en-US', { timeZone: profile.timezone, weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    weekdayFormatters.set(profile.timezone, format);
  }
  const parts = Object.fromEntries(format.formatToParts(new Date(nowMs)).map((part) => [part.type, part.value]));
  if (parts.weekday === 'Sat' || parts.weekday === 'Sun') return false;
  const minute = Number(parts.hour) * 60 + Number(parts.minute);
  return minute >= profile.sessionOpenMinutes && minute < profile.sessionCloseMinutes + graceMinutes;
}

/**
 * Replaces rows with the same time, inserts sessions missing from the existing series (for example
 * a day the source left empty and later rebuilt) and appends newer ones. Rows older than the
 * existing first bar are ignored, so older history is never extended or rewritten.
 */
export function mergeDailyBars(existing: readonly Bar[], recent: readonly Bar[]): Bar[] {
  if (!existing.length) return [...recent];
  const first = existing[0]!.time;
  const updates = recent.filter((bar) => bar.time >= first);
  if (!updates.length) return [...existing];
  const byTime = new Map(existing.map((bar) => [bar.time, bar]));
  for (const bar of updates) byTime.set(bar.time, bar);
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

/**
 * Rebuilds the current week/month bar from daily rows, like the provider's calendar rebuild. Returns
 * the patched bars, or null when the daily rows do not cover the whole period (the caller keeps what it has).
 */
export function mergePeriodBars(existing: readonly Bar[], daily: readonly Bar[], timeframe: '1W' | '1M', market: MarketProfile): Bar[] | null {
  const newest = daily.at(-1);
  if (!newest || !existing.length) return null;
  const period = calendarPeriodStart(newest.time, timeframe, market);
  const rows = daily.filter((bar) => calendarPeriodStart(bar.time, timeframe, market) === period);
  // The first daily row must belong to an earlier period, so no day of this one is missing.
  if (!rows.length || calendarPeriodStart(daily[0]!.time, timeframe, market) === period) return null;
  const last = existing.at(-1)!;
  if (period < last.time) return null;
  const bar: Bar = {
    time: period,
    open: rows[0]!.open,
    high: Math.max(...rows.map((row) => row.high)),
    low: Math.min(...rows.map((row) => row.low)),
    close: rows.at(-1)!.close,
    volume: rows.reduce((sum, row) => sum + row.volume, 0),
  };
  return period === last.time ? [...existing.slice(0, -1), bar] : [...existing, bar];
}

/** Symbols this feed can serve: Yahoo stocks and indices, not the world-asset series. */
export function isLiveSymbol(symbol: string): boolean {
  try {
    return !worldAssetFor(symbol) && !!normalizeSymbol(symbol);
  } catch {
    return false;
  }
}

export function quotesUrl(proxyUrl: string, symbols: readonly string[]): string {
  const separator = proxyUrl.includes('?') ? '&' : '?';
  return `${proxyUrl}${separator}quotes=${symbols.map(encodeURIComponent).join(',')}`;
}

/** A meta close alone cannot settle a daily candle. MIS supplies the whole regular
 * OHLC in one row; Yahoo must additionally repeat the daily high and low in metadata. */
function corroboratedTaiwanRange(raw: unknown, result: BarResult, symbol: string): LiveDaily['taiwanRange'] {
  const quote = result.quote, bar = result.bars.at(-1), market = result.market;
  if (!market || !/^\d{4,6}[A-Z]?\.TW(?:O)?$/.test(symbol) || !quote || !bar || quote.regularSessionPrint?.asOf !== quote.asOf
      || calendarDate(quote.asOf, market) !== calendarDate(bar.time, market) || bar.close !== quote.price) return;
  const meta = (raw as {chart?:{result?:{meta?:Record<string,unknown>}[]}})?.chart?.result?.[0]?.meta;
  if (quote.source === TWSE_MIS_SOURCE || (meta?.regularMarketDayHigh === bar.high && meta?.regularMarketDayLow === bar.low
      && (meta.regularMarketOpen == null || meta.regularMarketOpen === bar.open))) return { asOf: quote.asOf, bar };
}

/** A fallback across a missing/late regular window needs more proof than time passing:
 * the cash index identity, venue and day, its regular print, and its native raw 1d bar.
 * A duplicate, repaired or intraday-rebuilt bar is not an independent receipt. */
type RawDailyRow = { meta?: Record<string, unknown>; timestamp?: unknown[] };
function rawDaily(raw: unknown) {
  return (raw as { chart?: { result?: RawDailyRow[] } })?.chart?.result?.[0];
}
function sourceMarkedExtended(meta: Record<string, unknown> | undefined, time: number | undefined) {
  return time !== undefined && !!meta && (meta.preMarketTime === time || meta.postMarketTime === time);
}
function asianCashDaily(first: RawDailyRow | undefined, result: BarResult, symbol: string): LiveDaily['asiaCashDaily'] {
  const venue = asianCashVenue(symbol);
  const quote = result.quote;
  if (!venue || !quote || quote.indexObservation?.asOf !== quote.asOf) return;
  const meta = first?.meta;
  if (!meta || meta.symbol !== symbol || meta.currency !== venue[1] || meta.exchangeTimezoneName !== indexZone(symbol) ||
      meta.instrumentType !== 'INDEX' || meta.dataGranularity !== '1d' || meta.regularMarketTime !== quote.asOf ||
      meta.regularMarketPrice !== quote.price || sourceMarkedExtended(meta, quote.asOf)) return;
  const day = foreignIndexPrintDate(symbol, quote.indexObservation);
  const latest = result.bars.at(-1);
  if (!day || !latest || foreignIndexDailyDate(symbol, latest.time) !== day ||
      result.normalization?.healedDailyClose?.time === latest.time || result.normalization?.liveBarBounds?.time === latest.time ||
      Math.abs(latest.close - quote.price) >= 0.005) return;
  const prior = result.bars.at(-2);
  if (prior && latest.open === prior.open && latest.high === prior.high && latest.low === prior.low &&
      latest.close === prior.close && latest.volume === prior.volume) return;
  const fill = meta.atlasIntradayFill;
  if (fill !== undefined && (!Array.isArray(fill) || fill.some(value => typeof value !== 'string' || !/^\d{4}-\d\d-\d\d$/.test(value) ||
      new Date(value).toJSON()?.slice(0, 10) !== value || value === day))) return;
  const stamps = first?.timestamp;
  if (!Array.isArray(stamps) || stamps.filter(t => typeof t === 'number' && foreignIndexDailyDate(symbol, t) === day).length !== 1) return;
  return { market: venue[0], day, time: quote.asOf, price: quote.price };
}

/** Normalizes one symbol of a batch with the same validation as the chart; returns null when no usable response remains. */
export function normalizeLive(raw: unknown, symbol: string, retrievedAt: number): LiveDaily | null {
  if (symbol === '^TWOII' && raw && typeof raw === 'object' && 'atlasTpexIndexDaily' in raw) {
    const rows: unknown = raw.atlasTpexIndexDaily;
    if (!Array.isArray(rows) || rows.length !== 2 || !Number.isFinite(retrievedAt)) return null;
    const market = getMarketProfile(symbol);
    const parsed = rows.flatMap(row => {
      if (!row || typeof row !== 'object' || typeof row.day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(row.day)) return [];
      const ms = Date.parse(row.day + 'T00:00:00Z');
      if (!Number.isFinite(ms) || !new Date(ms).toISOString().startsWith(row.day)) return [];
      const { open, high, low, close } = row;
      if (![open, high, low, close].every(value => typeof value === 'number' && Number.isFinite(value) && value > 0) ||
          low > Math.min(open, close) || high < Math.max(open, close)) return [];
      return [{ day: String(row.day), bar: { time: marketDateTime(row.day, market.sessionOpenMinutes, market),
        open: Number(open), high: Number(high), low: Number(low), close: Number(close), volume: 0, volumeUnknown: true } satisfies Bar }];
    });
    const [prev, latest] = parsed;
    if (!prev || !latest || prev.day >= latest.day || latest.day !== calendarDate(retrievedAt, market)) return null;
    const asOf = marketDateTime(latest.day, market.sessionCloseMinutes, market);
    if (asOf > retrievedAt) return null;
    const price = latest.bar.close;
    const source = '證券櫃檯買賣中心（TPEx）官方日 K';
    const bars = [prev.bar, latest.bar];
    return { symbol, bars, retrievedAt, source, officialTpexCloseDay: latest.day, missingVolumeAt: bars.map(bar => bar.time),
      quote: { symbol, asOf, price, change: price - prev.bar.close, changePercent: (price / prev.bar.close - 1) * 100,
        retrievedAt, market, source, dataState: 'delayed', cacheStatus: 'fresh' } };
  }
  try {
    const result: BarResult = normalizeYahooResponse(raw, retrievedAt, '1D', symbol);
    const quote = result.quote && { ...result.quote, market: result.market, source: (result.quote.source ?? YAHOO_SOURCE).replace(YAHOO_SOURCE, EDGE_YAHOO_SOURCE) };
    const rawRow = rawDaily(raw);
    const sydneyObservation = result.indexObservation?.sydneyCashIndex && !sourceMarkedExtended(rawRow?.meta, result.indexObservation.asOf)
      ? result.indexObservation : undefined;
    const taiwanRange = corroboratedTaiwanRange(raw, result, symbol);
    const asiaCashDaily = asianCashDaily(rawRow, result, symbol);
    return { symbol, bars: result.bars, ...(quote ? { quote } : {}), ...(taiwanRange ? {taiwanRange} : {}), retrievedAt,
      ...(sydneyObservation ? { sydneyObservation } : {}), ...(asiaCashDaily ? { asiaCashDaily } : {}),
      ...(result.normalization?.healedDailyClose ? { healedDailyCloseAt: result.normalization.healedDailyClose.time } : {}),
      ...(result.missingVolumeAt?.length ? { missingVolumeAt: result.missingVolumeAt } : {}),
      ...(result.nativeDailyVolumeReceipt ? {nativeDailyVolumeReceipt:result.nativeDailyVolumeReceipt} : {}),
      source: result.source.replace(YAHOO_SOURCE, EDGE_YAHOO_SOURCE) };
  } catch {
    return null;
  }
}

/** A Taiwan print older than this is shown as delayed, even when the exchange supplied it. */
const TAIWAN_LIVE_SECONDS = 180;

/**
 * When the exchange feed misses a beat the function answers with Yahoo's row, about 20 minutes
 * behind. Prices never move back in time: keep the newer same-day print, with its own clock,
 * until the source catches up with it.
 */
export function keepNewerTaiwanPrint(last: LiveDaily | undefined, value: LiveDaily, nowSeconds: number): LiveDaily {
  const shown = last?.quote, next = value.quote, market = getMarketProfile(value.symbol);
  if (!last || !shown || market.market !== 'TW' || !shown.source?.includes(TWSE_MIS_SOURCE)
      || calendarDate(shown.asOf, market) !== calendarDate(nowSeconds, market) || (next && next.asOf >= shown.asOf)) return value;
  return { ...last, listedFlow: value.listedFlow, // never a previous response's access hint
    quote: { ...shown, dataState: nowSeconds - shown.asOf > TAIWAN_LIVE_SECONDS ? 'delayed' : 'live' } };
}

interface Entry {
  listeners: Map<LiveListener, LiveSubscriptionOptions>;
  fetchedAt: number;
  lastAttemptAt?: number; // independent from freshness: a failed request is still an attempt
  last?: LiveDaily;
}

export interface LiveQuoteFeedOptions {
  fetcher?: typeof fetch;
  timeoutMs?: number;
  now?: () => number;
  /** Defaults to document visibility. */
  visible?: () => boolean;
  inSession?: (symbol: string, nowMs: number) => boolean;
  calendar?: MarketCalendarStore;
  /** Login/quota gate; default the site-wide `marketProxyAccess`. */
  access?: MarketProxyAccess;
  /** Document lifetime; each run retains the signal it started with. */
  lifetime?: () => AbortSignal | undefined;
}

export class LiveQuoteFeed {
  private readonly entries = new Map<string, Entry>();
  private readonly warm = new Map<string, Pick<Entry, 'fetchedAt' | 'last'>>();
  private readonly fetcher: typeof fetch;
  private readonly timeoutMs: number;
  private readonly now: () => number;
  private readonly visible: () => boolean;
  private readonly inSession: (symbol: string, nowMs: number) => boolean;
  private readonly calendar: MarketCalendarStore;
  private readonly loadCalendar: boolean;
  private readonly lifetime: () => AbortSignal | undefined;
  private interval = LIVE_INTERVAL_MS;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private kickTimer: ReturnType<typeof setTimeout> | null = null;
  private running: Promise<void> | null = null;
  private refreshRequested = false;
  private onVisibility: (() => void) | null = null;
  private onPageShow: (() => void) | null = null;
  private stopAccess: (() => void) | null = null;
  private readonly access: MarketProxyAccess;
  private readonly updateListeners = new Set<(atMs: number) => void>();
  /** Milliseconds of the last batch that came back (0 before the first). */
  lastUpdatedAt = 0;

  constructor(readonly proxyUrl: string, options: LiveQuoteFeedOptions = {}) {
    this.fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    this.timeoutMs = options.timeoutMs ?? 15_000;
    this.now = options.now ?? Date.now;
    this.visible = options.visible ?? (() => typeof document === 'undefined' || !document.hidden);
    this.calendar = options.calendar ?? marketCalendar;
    this.access = options.access ?? marketProxyAccess;
    this.lifetime = options.lifetime ?? (() => pageLifetime?.current.signal);
    this.loadCalendar = !options.inSession;
    this.inSession = options.inSession ?? ((symbol, nowMs) => liveCalendarOpen(this.calendar, symbol, nowMs)
      ?? inRegularSession(getMarketProfile(symbol), nowMs));
  }

  get currentInterval(): number {
    return this.interval;
  }

  /** Read the current subscription's validated observation; does not fetch or start a timer. */
  latest(symbol: string): LiveDaily | undefined {
    return this.entries.get(symbol)?.last;
  }

  /** Called with the receive time of every batch that came back, for an "updated at" label. */
  onUpdate(listener: (atMs: number) => void): () => void {
    this.updateListeners.add(listener);
    return () => this.updateListeners.delete(listener);
  }

  /** Starts live updates for a symbol; the returned function stops them. */
  subscribe(symbolInput: string, listener: LiveListener, options: LiveSubscriptionOptions = {}): () => void {
    if (!this.proxyUrl || !isLiveSymbol(symbolInput)) return () => undefined;
    const symbol = normalizeSymbol(symbolInput);
    let entry = this.entries.get(symbol);
    const requested = Number.isFinite(options.minIntervalMs) ? Math.max(LIVE_INTERVAL_MS, options.minIntervalMs!) : LIVE_INTERVAL_MS;
    if (!entry) {
      const cached = this.warm.get(symbol);
      const reuseFor = options.minIntervalMs === undefined ? FRESH_MS : requested;
      this.entries.set(symbol, (entry = { listeners: new Map(), fetchedAt: cached && this.now()-cached.fetchedAt < reuseFor ? cached.fetchedAt : 0,
        ...(cached?.last ? { last: cached.last } : {}) }));
      this.warm.delete(symbol);
    } else if (entry.last && requested < this.minimumInterval(entry) && this.now()-entry.fetchedAt >= FRESH_MS) {
      entry.fetchedAt = 0;
    }
    const last = entry.last;
    const recent = last && this.now() - last.retrievedAt * 1000 < FRESH_MS;
    if (options.freshOnSubscribe && !recent) entry.fetchedAt = 0;
    entry.listeners.set(listener, options);
    if (last && (!options.freshOnSubscribe || recent)) queueMicrotask(() => entry!.listeners.has(listener) && listener(last));
    this.start();
    this.kick();
    let subscribed = true;
    return () => {
      if (!subscribed) return;
      subscribed = false;
      entry!.listeners.delete(listener);
      if (!entry!.listeners.size) {
        this.entries.delete(symbol);
        this.remember(symbol, { fetchedAt: entry!.fetchedAt, last: entry!.last });
      }
      if (!this.entries.size) this.stop();
    };
  }

  private remember(symbol: string, value: Pick<Entry, 'fetchedAt' | 'last'>) {
    this.warm.delete(symbol); this.warm.set(symbol, value);
    while (this.warm.size > 400) this.warm.delete(this.warm.keys().next().value!);
  }

  private minimumInterval(entry: Entry): number {
    return Math.min(...[...entry.listeners.values()].map(options => Number.isFinite(options.minIntervalMs)
      ? Math.max(LIVE_INTERVAL_MS, options.minIntervalMs!) : LIVE_INTERVAL_MS));
  }

  /** Explicit retry uses the existing batched feed, without adding a polling loop. */
  async refresh(symbol: string): Promise<LiveDaily> {
    // Signed out or over quota: say so, without a request.
    if (this.proxyUrl && isLiveSymbol(symbol) && !this.access.canRequest()) await this.access.authorize();
    let latest: LiveDaily | undefined;
    const stop = this.subscribe(symbol, value => { latest = value; });
    const entry = this.entries.get(normalizeSymbol(symbol));
    if (!entry) { stop(); throw new Error('即時報價代理尚未設定'); }
    const previous = entry.last;
    entry.fetchedAt = 0;
    try {
      if (this.running) await this.running;
      await this.poll(false);
      if (!latest || latest === previous) throw new Error('即時報價來源暫時無法取得');
      return latest;
    } finally { stop(); }
  }

  /** Fetches subscribers that have nothing recent (new symbols), whatever the session. */
  private kick() {
    if (this.kickTimer) return;
    this.kickTimer = setTimeout(() => {
      this.kickTimer = null;
      if (this.running) {
        // A symbol opened mid-batch still needs its first fetch once that batch finishes.
        void this.running.finally(() => { if (this.entries.size) this.kick(); });
        return;
      }
      void this.poll(false);
    }, 250);
  }

  private start() {
    // Signing in (or a quota window reopening) fetches the symbols that are still waiting.
    this.stopAccess ??= this.access.subscribe(() => { if (this.access.canRequest()) this.kick(); });
    if (typeof window !== 'undefined' && !this.onPageShow) {
      // kick waits for an aborted batch to settle before starting the restored page.
      this.onPageShow = () => this.kick();
      window.addEventListener('pageshow', this.onPageShow);
    }
    if (this.timer) return;
    this.schedule();
    if (typeof document !== 'undefined' && !this.onVisibility) {
      this.onVisibility = () => {
        if (this.visible()) void this.poll(true);
      };
      document.addEventListener('visibilitychange', this.onVisibility);
    }
  }

  private stop() {
    if (this.timer) clearTimeout(this.timer);
    if (this.kickTimer) clearTimeout(this.kickTimer);
    this.timer = this.kickTimer = null;
    this.stopAccess?.();
    this.stopAccess = null;
    if (this.onVisibility) document.removeEventListener('visibilitychange', this.onVisibility);
    this.onVisibility = null;
    if (this.onPageShow) window.removeEventListener('pageshow', this.onPageShow);
    this.onPageShow = null;
  }

  private schedule() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.poll(true).finally(() => this.entries.size && this.schedule());
    }, this.interval);
  }

  /** `periodic`: also refresh in-session symbols older than the interval. */
  poll(periodic: boolean): Promise<void> {
    // A subscription kick may be waiting on a calendar retry when the minute
    // tick arrives. Keep the kick's initial reads AND the in-session refresh.
    this.refreshRequested ||= periodic;
    if (this.running) return this.running;
    this.running = this.run(periodic).finally(() => {
      this.running = null;
      this.refreshRequested = false;
    });
    return this.running;
  }

  private async run(periodic: boolean) {
    const lifetime = this.lifetime();
    if (lifetime?.aborted || !this.visible()) return;
    // Signed out or over quota: nothing is due and nothing is marked as fetched.
    if (!this.access.canRequest()) try { await this.access.authorize(); } catch { return; }
    if (lifetime?.aborted) return;
    const calendar = this.loadCalendar ? this.calendar.ensure(this.now()) : undefined;
    // Keep the cancellation checkpoint and let a concurrent minute tick join.
    if (calendar && !periodic) await Promise.resolve();
    // Only a cold batch can fetch without a session decision. Mixed / warm
    // subscriptions must still wait for a retry to identify holidays.
    const opening = calendar && !this.refreshRequested &&
      [...this.entries.values()].every(entry => !entry.fetchedAt && !entry.last);
    if (calendar && !opening) await calendar;
    if (lifetime?.aborted || !this.visible()) return;
    const now = this.now();
    const closing = new Map<string, number>();
    const closeSymbols = new Set<string>();
    for (const [symbol, entry] of this.entries) {
      if (!/^\d{4,6}[A-Z]?\.TW(?:O)?$/.test(symbol) || ![...entry.listeners.values()].some(o => o.awaitTaiwanClose)) continue;
      const profile = getMarketProfile(symbol);
      const close = taiwanCloseDue(profile, now / 1000, this.calendar.session(profile, now));
      if (close === null) continue;
      closing.set(symbol, close);
      if (now / 1000 < close + 3600 && entry.last?.taiwanRange?.asOf !== close) closeSymbols.add(symbol);
    }
    // No continuous closed-market polling. Recheck missing cash closes at three
    // fixed milestones; a fresh official row ends the catch-up. An offline or
    // rate-limited response cannot cause the same milestone to be retried each minute.
    const lateIndices = new Set<string>();
    for (const [symbol, entry] of this.entries) {
      const venue = symbol === '^TWOII' ? 'TW' : symbol === '^AXJO' ? 'AU' : asianCashVenue(symbol)?.[0];
      if (!venue) continue;
      const day = venue === 'TW' ? calendarDate(now / 1000, getMarketProfile(symbol)) : foreignIndexPrintDate(symbol, { asOf: now / 1000 });
      const session = day ? this.calendar.sessionForDate(venue, day) : undefined;
      if (!session || !day) continue;
      const last = entry.last;
      const print = last?.asiaCashDaily;
      const au = last?.sydneyObservation;
      const bar = last?.bars.at(-1);
      const settled = last?.officialTpexCloseDay === day ||
        (venue === 'TW' && last?.quote?.dataState === 'live' && last.quote.asOf === session.close) ||
        (print && last && print.time <= last.retrievedAt && print.day === day && print.time >= session.close + (venue === 'HK' ? 480 : 0) &&
          (venue !== 'HK' || last.retrievedAt >= session.close + 600)) ||
        (venue === 'AU' && last && au?.asOf && au.asOf <= last.retrievedAt && last.retrievedAt >= session.close + 900 &&
          au.regular && au.sydneyCashIndex?.price && bar &&
          foreignIndexPrintDate(symbol, au) === day && au.asOf >= Math.max(au.regular.end, session.close + (session.earlyClose ? 60 : 660)) &&
          au.sydneyCashIndex.rawDailyTimes.includes(bar.time) && Math.abs(au.sydneyCashIndex.price - bar.close) < 0.005);
      if (!settled && [15, 90, 240].some(minutes => {
        const at = (session.close + minutes * 60) * 1000;
        return Math.max(entry.lastAttemptAt ?? 0, entry.fetchedAt) < at && at <= now;
      })) lateIndices.add(symbol);
    }
    const due = [...this.entries].filter(([symbol, entry]) =>
      now - entry.fetchedAt >= FRESH_MS &&
      // Opening still reads the last close once. Closed sessions retry only for
      // an explicitly pending settlement or one of the dated milestones above.
      (!periodic || !this.loadCalendar || liveCalendarOpen(this.calendar, symbol, now) !== false || closeSymbols.has(symbol) || lateIndices.has(symbol)) &&
      (!entry.fetchedAt || (this.refreshRequested && now - entry.fetchedAt >= (this.minimumInterval(entry) > LIVE_INTERVAL_MS
        ? Math.max(this.minimumInterval(entry), this.interval - 5000) : this.interval - 5000) && (this.inSession(symbol, now) || closeSymbols.has(symbol) || lateIndices.has(symbol)))))
      .map(([symbol]) => symbol);
    let failed = false;
    for (let i = 0; i < due.length; i += MAX_BATCH) {
      if (lifetime?.aborted) return;
      const batch = due.slice(i, i + MAX_BATCH);
      for (const symbol of batch) {
        const entry = this.entries.get(symbol);
        if (entry) entry.fetchedAt = entry.lastAttemptAt = now;
      }
      const controller = new AbortController();
      const signal = lifetime ? AbortSignal.any([controller.signal, lifetime]) : controller.signal;
      const timeout = setTimeout(() => controller.abort(new DOMException('Quote batch timed out', 'TimeoutError')), this.timeoutMs);
      try {
        const closes = batch.filter(symbol => closeSymbols.has(symbol));
        const url = quotesUrl(this.proxyUrl, batch) + (closes.length ? '&twClose=' + closes.map(encodeURIComponent).join(',') : '');
        const response = await this.access.fetch(this.fetcher, url, { headers: { Accept: 'application/json' }, signal });
        lifetime?.throwIfAborted();
        if (!response.ok) throw new Error(`quotes ${response.status}`);
        const body = (await response.json()) as { results?: Record<string, unknown>; errors?: Record<string, string>; listedFlow?: boolean };
        lifetime?.throwIfAborted();
        const retrievedAt = this.now() / 1000;
        if (opening) {
          await calendar;
          lifetime?.throwIfAborted();
        }
        if (Object.values(body.errors ?? {}).includes('rate_limited')) failed = true;
        this.lastUpdatedAt = retrievedAt * 1000;
        for (const symbol of batch) {
          const raw = body.results?.[symbol];
          let value = raw === undefined ? null : normalizeLive(raw, symbol, retrievedAt);
          if (value && body.listedFlow === true && symbol.endsWith('.TW')) value.listedFlow = true;
          const entry = this.entries.get(symbol);
          if (!entry) { if (value) this.remember(symbol, { fetchedAt: now, last: value }); continue; }
          // A slower Yahoo batch in the usual 15-minute grace period must not undo
          // a confirmed 13:30 print (or its OHLC) already seen by this chart.
          const close = closing.get(symbol);
          if (close !== undefined && entry.last && atTaiwanClose(entry.last.quote, close)
              && (!atTaiwanClose(value?.quote, close) || (entry.last.taiwanRange?.asOf === close && value?.taiwanRange?.asOf !== close))) {
            // Carry prices, never a previous response's optional access hint.
            value = { ...entry.last, listedFlow: value?.listedFlow };
          }
          if (value) value = keepNewerTaiwanPrint(entry.last, value, retrievedAt);
          if (!value) {
            for (const options of entry.listeners.values()) options.onError?.();
            continue;
          }
          entry.last = value;
          entry.fetchedAt = Math.max(entry.fetchedAt, now);
          for (const listener of entry.listeners.keys()) listener(value);
        }
        for (const listener of [...this.updateListeners]) listener(this.lastUpdatedAt);
      } catch (error) {
        if (lifetime?.aborted) {
          // Departure is not an upstream failure, and an interrupted fetch is not
          // fresh. Unsubscribe may already have moved its timestamp to warm.
          for (const symbol of batch) {
            const entry = this.entries.get(symbol) ?? this.warm.get(symbol);
            if (entry?.fetchedAt === now) entry.fetchedAt = 0;
          }
          return;
        }
        // Retried on the next tick even outside the session (an unanswered first fetch counts as none).
        // A 401/429 closes the gate instead: nothing is retried until it reopens.
        const signedOut = isMarketLoginRequired(error);
        for (const symbol of batch) {
          const entry = this.entries.get(symbol);
          if (!signedOut) for (const options of entry?.listeners.values() ?? []) options.onError?.();
          if (entry && (!entry.last || signedOut || isMarketQuotaError(error))) entry.fetchedAt = 0;
        }
        failed = true;
        break;
      } finally {
        clearTimeout(timeout);
      }
    }
    if (!due.length) return;
    const next = failed ? Math.min(this.interval * 2, LIVE_MAX_INTERVAL_MS) : LIVE_INTERVAL_MS;
    if (next !== this.interval) {
      this.interval = next;
      if (this.timer) this.schedule();
    }
  }
}

let shared: LiveQuoteFeed | null = null;
/** The site-wide feed (one poll loop for every page). */
export function liveQuotes(): LiveQuoteFeed {
  shared ??= new LiveQuoteFeed(defaultMarketProxyUrl());
  return shared;
}

/** Same times and OHLCV, bar for bar. */
export function sameBars(a: readonly Bar[], b: readonly Bar[]): boolean {
  return a.length === b.length && a.every((bar, i) => {
    const other = b[i]!;
    return bar.time === other.time && bar.open === other.open && bar.high === other.high &&
      bar.low === other.low && bar.close === other.close && bar.volume === other.volume;
  });
}

const liveClock = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
export function formatLiveTime(atMs: number): string {
  return `${liveClock.format(atMs)} 台北`;
}
