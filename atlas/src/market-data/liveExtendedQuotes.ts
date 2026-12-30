import { z } from 'zod';
import type { ExtendedPrice } from './extendedQuotes';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, sessionDate } from './MarketProfile';
import { extendedWindowAt, extendedWindowsFor, type SessionCalendar, type ExtendedMode } from './extendedMarketHours';
export { extendedWindowAt, extendedWindowsFor, type ExtendedWindow, type ExtendedMode } from './extendedMarketHours';
import { marketProxyAccess, type MarketProxyAccess } from './marketProxyAccess';

/**
 * Live US pre/post-market price of the open chart. While a US stock chart is visible during New York
 * pre-market (04:00–09:30) or post-market (16:00–20:00, 13:00–17:00 after an early close) on a trading
 * day, the site asks `market-chart` for one symbol's 1-minute bars with `prepost=1` once a minute. The
 * price is Yahoo's delayed data, never presented as real-time. When this fails or finds no trade, the
 * published snapshot (extendedQuotes.ts) is still shown through selectExtendedQuote.
 */
export const LIVE_EXTENDED_INTERVAL_MS = 60_000;
export const LIVE_EXTENDED_SOURCE = 'Yahoo 延遲行情';
const US = getMarketProfile();

export interface LiveExtendedQuote extends Partial<Record<ExtendedMode, ExtendedPrice>> {
  symbol: string;
  /** A well-formed empty 1m response for this exact New York window; not a price. */
  emptySessionStart?: number;
  /** Unix seconds the response arrived. */
  retrievedAt: number;
}

/** Future time to check the public snapshot. Outside a window there is only a wake at the next opening. */
export function nextExtendedSnapshotWake(now: number, intervalMs: number, calendar: SessionCalendar = marketCalendar): number | null {
  if (!Number.isFinite(now)) return null;
  const current = extendedWindowAt(now / 1000, calendar);
  if (current) return Math.min(now + intervalMs, current.end * 1000);
  const day = Date.parse(sessionDate(now / 1000, US) + 'T12:00:00Z');
  for (let i = 0; i <= 7; i++) {
    const date = new Date(day + i * 86400_000).toISOString().slice(0, 10);
    const next = extendedWindowsFor(date, calendar).find(window => window.start * 1000 > now);
    if (next) return next.start * 1000;
  }
  return null;
}

const series = z.array(z.number().finite().nullable().catch(null)).catch([]);
const chartSchema = z.object({
  chart: z.object({
    result: z.array(z.object({
      meta: z.object({
        symbol: z.string(),
        hasPrePostMarketData: z.boolean().optional(),
        dataGranularity: z.string().optional(),
        exchangeTimezoneName: z.string().optional(),
        preMarketPrice: z.number().finite().positive().optional().catch(undefined),
        preMarketTime: z.number().int().positive().optional().catch(undefined),
        postMarketPrice: z.number().finite().positive().optional().catch(undefined),
        postMarketTime: z.number().int().positive().optional().catch(undefined),
      }),
      timestamp: z.array(z.number().int().positive()).catch([]),
      indicators: z.object({ quote: z.array(z.object({ open: series.optional(), high: series.optional(), low: series.optional(), close: series.optional(), volume: series.optional() })).catch([]) }).optional(),
    })).min(1),
  }),
});

const positive = (value: number | null | undefined): value is number => typeof value === 'number' && Number.isFinite(value) && value > 0;

/**
 * Keep the existing volume-qualified trade/meta path. Yahoo can also return an entire extended
 * session with changing OHLC but volume=0. Only a bounded non-flat 1m bar, explicitly from a US
 * pre/post feed, may supply a newer *reference*. Never infer trades from a repeated close.
 */
export function extendedFromChart(raw: unknown, symbol: string, retrievedAt: number, calendar: SessionCalendar = marketCalendar): LiveExtendedQuote | null {
  const parsed = chartSchema.safeParse(raw);
  if (!parsed.success) return null;
  const result = parsed.data.chart.result[0]!;
  if (result.meta.symbol.trim().toUpperCase() !== symbol) return null;
  const times = result.timestamp;
  const bars = result.indicators?.quote[0];
  const references: Partial<Record<ExtendedMode, ExtendedPrice>> = {};
  const canReference = result.meta.hasPrePostMarketData && result.meta.dataGranularity === '1m'
    && result.meta.exchangeTimezoneName === US.timezone;
  const value: LiveExtendedQuote = { symbol, retrievedAt };
  // Before the first minute print Yahoo can already provide a dated session quote.
  // Choose the NY day from both sources, not yesterday's bars alone. Only an
  // observed price in its own exchange window can advance that day.
  const lastBarTime = times.reduce((last, at) => at <= retrievedAt && at > last ? at : last, 0);
  const meta: Partial<Record<ExtendedMode, ExtendedPrice>> = {};
  let latestTime = lastBarTime;
  for (const mode of ['pre', 'post'] as const) {
    const price = mode === 'pre' ? result.meta.preMarketPrice : result.meta.postMarketPrice;
    const time = mode === 'pre' ? result.meta.preMarketTime : result.meta.postMarketTime;
    if (!positive(price) || !time || time > retrievedAt || extendedWindowAt(time, calendar)?.mode !== mode) continue;
    meta[mode] = { price, asOf: time, source: LIVE_EXTENDED_SOURCE };
    latestTime = Math.max(latestTime, time);
  }
  const newestDate = latestTime ? sessionDate(latestTime, US) : undefined;
  const windows = newestDate ? extendedWindowsFor(newestDate, calendar) : [];
  for (let i = times.length - 1; i >= 0; i--) {
    const time = times[i]!, price = bars?.close?.[i], traded = bars?.volume?.[i];
    if (time > retrievedAt || !positive(price)) continue;
    const mode = windows.find(w => time >= w.start && time < w.end)?.mode;
    if (!mode) continue;
    if (typeof traded === 'number' && Number.isFinite(traded) && traded > 0) {
      if (time > (value[mode]?.asOf ?? 0)) value[mode] = { price, asOf: time, source: LIVE_EXTENDED_SOURCE };
    } else if (canReference && traded === 0 && time > (references[mode]?.asOf ?? 0)) {
      const open = bars?.open?.[i], high = bars?.high?.[i], low = bars?.low?.[i];
      if (positive(open) && positive(low) && positive(high) && high > low
        && low <= Math.min(open, price) && Math.max(open, price) <= high) {
        references[mode] = { price, asOf: time, source: LIVE_EXTENDED_SOURCE, indicative: true };
      }
    }
  }
  for (const mode of ['pre', 'post'] as const) {
    const quote = meta[mode];
    if (!value[mode] && quote && sessionDate(quote.asOf, US) === newestDate) value[mode] = quote;
  }
  for (const mode of ['pre', 'post'] as const) {
    const ref = references[mode];
    if (ref && ref.asOf > (value[mode]?.asOf ?? 0)) value[mode] = ref;
  }
  return value.pre || value.post ? value : null;
}

/** The function URL for one symbol's live extended bars (1m, today, pre/post included). */
export function liveExtendedUrl(proxyUrl: string, symbol: string): string {
  const separator = proxyUrl.includes('?') ? '&' : '?';
  return `${proxyUrl}${separator}symbol=${encodeURIComponent(symbol)}&interval=1m&range=1d&events=0&prepost=1`;
}

export interface LiveExtendedFetchOptions {
  proxyUrl?: string;
  fetcher?: typeof fetch;
  access?: MarketProxyAccess;
  calendar?: SessionCalendar;
  now?: () => number;
  timeoutMs?: number;
  signal?: AbortSignal;
}

export class LiveExtendedResponseError extends Error {
  constructor(readonly status: number, readonly retryAt: number) {
    super(`盤前盤後即時價格載入失敗（HTTP ${status}）`);
    this.name = 'LiveExtendedResponseError';
  }
}

function responseRetryAt(response: Response, now: number): number {
  const header = response.headers.get('Retry-After');
  if (!header) return 0;
  if (/^\d+$/.test(header)) return now + Number(header) * 1000;
  return Date.parse(header) || 0;
}

// Positive observations keep their existing tolerant decoder. Negative evidence is stricter:
// the decoder's fallback empty arrays, a wrong ticker, an HTTP error or stale bars are not no-trade evidence.
const nullablePrices = z.array(z.number().finite().positive().nullable());
const verifiedEmptyChart = z.object({ chart: z.object({
  error: z.null().optional(),
  result: z.tuple([z.object({
    meta: z.object({
      symbol: z.string(), hasPrePostMarketData: z.literal(true), dataGranularity: z.literal('1m'),
      exchangeTimezoneName: z.literal('America/New_York'),
      preMarketTime: z.number().int().positive().nullish(), preMarketPrice: z.number().finite().positive().nullish(),
      postMarketTime: z.number().int().positive().nullish(), postMarketPrice: z.number().finite().positive().nullish(),
    }),
    timestamp: z.array(z.number().int().positive()),
    indicators: z.object({ quote: z.array(z.object({
      open: nullablePrices.optional(), high: nullablePrices.optional(), low: nullablePrices.optional(), close: nullablePrices.optional(),
      volume: z.array(z.number().finite().nonnegative().nullable()).optional(),
    })).max(1) }),
  })]),
}) });

function emptySessionStart(raw: unknown, symbol: string, at: number, calendar: SessionCalendar, result: LiveExtendedQuote | null) {
  const window = extendedWindowAt(at, calendar);
  if (!window || (result?.[window.mode]?.asOf ?? 0) >= window.start) return;
  const verified = verifiedEmptyChart.safeParse(raw);
  if (!verified.success) return;
  const { meta, timestamp, indicators } = verified.data.chart.result[0];
  if (meta.symbol.trim().toUpperCase() !== symbol) return;
  const time = window.mode === 'pre' ? meta.preMarketTime : meta.postMarketTime;
  const price = window.mode === 'pre' ? meta.preMarketPrice : meta.postMarketPrice;
  if ((time == null) !== (price == null) || (time != null && time >= window.start)) return;
  const bars = indicators.quote[0];
  if (bars && Object.values(bars).some(values => values && values.length !== timestamp.length)) return;
  if (!timestamp.length) return window.start; // Explicit empty series, not a missing/malformed timestamp field.
  if (!bars?.close || !bars.volume || timestamp.some((t, i) => t > at || (i > 0 && t <= timestamp[i - 1]!))) return;
  if (sessionDate(timestamp[timestamp.length - 1]!, US) !== sessionDate(at, US)) return;
  // Flat, explicitly zero-volume bars carry no verified print. Missing volume or inconsistent OHLC is inconclusive.
  for (let i = 0; i < timestamp.length; i++) {
    if (timestamp[i]! < window.start) continue;
    const close = bars.close[i];
    if (bars.volume[i] !== 0 || close == null || bars.open?.[i] !== close || bars.high?.[i] !== close || bars.low?.[i] !== close) return;
  }
  return window.start;
}

/** One `market-chart` request through the shared login/quota gate; throws on any failure. */
export async function fetchLiveExtendedQuote(symbol: string, options: LiveExtendedFetchOptions = {}): Promise<LiveExtendedQuote | null> {
  const proxyUrl = (options.proxyUrl ?? defaultMarketProxyUrl()).trim();
  if (!proxyUrl) throw new Error('尚未設定行情代理網址');
  const controller = new AbortController();
  const forward = () => controller.abort(options.signal?.reason);
  options.signal?.throwIfAborted();
  options.signal?.addEventListener('abort', forward, { once: true });
  const timer = setTimeout(() => controller.abort(new DOMException('Timed out', 'TimeoutError')), options.timeoutMs ?? 15_000);
  try {
    const fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    const response = await (options.access ?? marketProxyAccess).fetch(fetcher, liveExtendedUrl(proxyUrl, symbol), {
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) throw new LiveExtendedResponseError(response.status, responseRetryAt(response, (options.now ?? Date.now)()));
    const raw: unknown = await response.json();
    const at = (options.now ?? Date.now)() / 1000;
    const calendar = options.calendar ?? marketCalendar;
    const result = extendedFromChart(raw, symbol, at, calendar);
    const checked = emptySessionStart(raw, symbol, at, calendar, result);
    return checked === undefined ? result : { ...result, symbol, retrievedAt: at, emptySessionStart: checked };
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', forward);
  }
}

export interface LiveExtendedWatchOptions {
  fetchQuote?: (symbol: string, signal: AbortSignal) => Promise<LiveExtendedQuote | null>;
  calendar?: Pick<MarketCalendarStore, 'sessionForDate' | 'ensure'>;
  now?: () => number;
  visible?: () => boolean;
  /** Receives `visibilitychange`; defaults to `document`. */
  visibilityTarget?: EventTarget;
  intervalMs?: number;
  lastAttemptAtMs?: () => number;
  onError?: (error: unknown) => void;
}

/**
 * Polls one symbol every `intervalMs` while the tab is visible and New York is in an extended window.
 * Hidden tabs and the regular session/overnight/closed days send nothing (outside a window it only
 * re-reads the clock once a minute); becoming visible resumes at once if the last request is older
 * than the interval. `null` means there is no verified quote; only `emptySessionStart` confirms a checked window
 * without a print. A failed request keeps the last value. The returned function stops everything and aborts a pending request.
 */
export function watchLiveExtendedQuote(symbol: string, listener: (value: LiveExtendedQuote | null) => void, options: LiveExtendedWatchOptions = {}): () => void {
  const calendar = options.calendar ?? marketCalendar;
  const now = options.now ?? Date.now;
  const visible = options.visible ?? (() => typeof document === 'undefined' || document.visibilityState !== 'hidden');
  const target = options.visibilityTarget ?? (typeof document === 'undefined' ? undefined : document);
  const interval = options.intervalMs ?? LIVE_EXTENDED_INTERVAL_MS;
  const fetchQuote = options.fetchQuote ?? ((value: string, signal: AbortSignal) => fetchLiveExtendedQuote(value, { signal, calendar }));
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let pending: AbortController | null = null;
  let lastRequest = options.lastAttemptAtMs?.() ?? Number.NEGATIVE_INFINITY;
  const clear = () => { if (timer) clearTimeout(timer); timer = null; };
  const schedule = (ms: number) => { clear(); if (!stopped) timer = setTimeout(() => void tick(), Math.max(0, ms)); };
  const tick = async () => {
    timer = null;
    if (stopped || pending || !visible()) return;
    const started = now();
    await calendar.ensure(started).catch(() => undefined);
    if (stopped || pending || !visible()) return;
    if (!extendedWindowAt(now() / 1000, calendar)) return schedule(interval);
    const wait = lastRequest + interval - now();
    if (wait > 0) return schedule(wait);
    lastRequest = now();
    const controller = (pending = new AbortController());
    try {
      const value = await fetchQuote(symbol, controller.signal);
      if (!stopped && !controller.signal.aborted) listener(value);
    } catch (error) {
      if (!stopped && !controller.signal.aborted) options.onError?.(error);
    } finally {
      if (pending === controller) pending = null;
    }
    if (!stopped && visible()) schedule(interval);
  };
  const onVisibility = () => {
    if (stopped) return;
    if (visible()) { if (!timer && !pending) void tick(); return; }
    clear();
    pending?.abort();
    pending = null;
  };
  target?.addEventListener('visibilitychange', onVisibility);
  void tick();
  return () => {
    stopped = true;
    clear();
    pending?.abort();
    pending = null;
    target?.removeEventListener('visibilitychange', onVisibility);
  };
}
