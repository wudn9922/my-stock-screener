import { z } from 'zod';
import type { ExtendedPrice } from './extendedQuotes';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, marketDateTime, sessionDate } from './MarketProfile';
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
const PRE_START_MINUTES = 4 * 60;
const POST_END_MINUTES = 20 * 60;
/** After an early close the post-market session lasts four hours (13:00–17:00). */
const EARLY_POST_SECONDS = 4 * 3600;
/** Same tolerance as selectExtendedQuote for timestamps slightly ahead of the local clock. */
const FUTURE_TOLERANCE_SECONDS = 300;

type SessionCalendar = Pick<MarketCalendarStore, 'sessionForDate'>;
export type ExtendedMode = 'pre' | 'post';
export interface ExtendedWindow { mode: ExtendedMode; start: number; end: number }
export interface LiveExtendedQuote extends Partial<Record<ExtendedMode, ExtendedPrice>> {
  symbol: string;
  /** Unix seconds the response arrived. */
  retrievedAt: number;
}

/**
 * The pre/post windows (Unix seconds, end exclusive) of one New York date. A day the published
 * calendar marks closed (weekend or holiday) has none; outside its coverage weekdays use fixed hours.
 */
export function extendedWindowsFor(date: string, calendar: SessionCalendar = marketCalendar): ExtendedWindow[] {
  const session = calendar.sessionForDate('US', date);
  if (session === null) return [];
  let open: number, close: number, earlyClose = false;
  if (session === undefined) {
    const weekday = new Date(`${date}T12:00:00Z`).getUTCDay();
    if (weekday === 0 || weekday === 6) return [];
    open = marketDateTime(date, US.sessionOpenMinutes, US);
    close = marketDateTime(date, US.sessionCloseMinutes, US);
  } else ({ open, close, earlyClose } = session);
  return [
    { mode: 'pre', start: marketDateTime(date, PRE_START_MINUTES, US), end: open },
    { mode: 'post', start: close, end: earlyClose ? close + EARLY_POST_SECONDS : marketDateTime(date, POST_END_MINUTES, US) },
  ];
}

/** The extended window containing `time` (Unix seconds), or null in the regular session, overnight and on closed days. */
export function extendedWindowAt(time: number, calendar: SessionCalendar = marketCalendar): ExtendedWindow | null {
  if (!Number.isFinite(time)) return null;
  return extendedWindowsFor(sessionDate(time, US), calendar).find((window) => time >= window.start && time < window.end) ?? null;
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
      indicators: z.object({ quote: z.array(z.object({ open: series.optional(), high: series.optional(), low: series.optional(), close: series.optional(), volume: series.optional() })).catch([]) }),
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
  const bars = result.indicators.quote[0];
  const references: Partial<Record<ExtendedMode, ExtendedPrice>> = {};
  const canReference = result.meta.hasPrePostMarketData && result.meta.dataGranularity === '1m'
    && result.meta.exchangeTimezoneName === US.timezone;
  const latest = retrievedAt + FUTURE_TOLERANCE_SECONDS;
  const value: LiveExtendedQuote = { symbol, retrievedAt };
  const current = times.filter((time) => time <= latest);
  // Only the response's latest New York trading date counts (an older session is the snapshot's job).
  const newestDate = current.length ? sessionDate(Math.max(...current), US) : undefined;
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
    if (value[mode]) continue;
    const price = mode === 'pre' ? result.meta.preMarketPrice : result.meta.postMarketPrice;
    const time = mode === 'pre' ? result.meta.preMarketTime : result.meta.postMarketTime;
    if (!positive(price) || !time || time > latest || extendedWindowAt(time, calendar)?.mode !== mode) continue;
    if (newestDate && sessionDate(time, US) !== newestDate) continue;
    value[mode] = { price, asOf: time, source: LIVE_EXTENDED_SOURCE };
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
    if (!response.ok) throw new Error(`盤前盤後即時價格載入失敗（HTTP ${response.status}）`);
    const raw: unknown = await response.json();
    return extendedFromChart(raw, symbol, (options.now ?? Date.now)() / 1000, options.calendar);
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
 * than the interval. `null` means the source had no extended trade; a failed request keeps the last
 * value. The returned function stops everything and aborts a pending request.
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

interface SharedExtendedWatch {
  listeners: Set<(value: LiveExtendedQuote | null) => void>;
  attemptedAt: number;
  value?: LiveExtendedQuote | null;
  stop?: () => void;
}
const sharedExtended = new Map<string, SharedExtendedWatch>();

/** Coalesce a chart/list transition and concurrent mounted views without bypassing the shared authorization gate. */
export function subscribeLiveExtendedQuote(symbol: string, listener: (value: LiveExtendedQuote | null) => void): () => void {
  let entry = sharedExtended.get(symbol);
  if (!entry) {
    entry = { listeners: new Set(), attemptedAt: -Infinity };
    sharedExtended.set(symbol, entry);
    if (sharedExtended.size > 80) {
      const idle = [...sharedExtended].find(([key, row]) => key !== symbol && !row.listeners.size);
      if (idle) sharedExtended.delete(idle[0]);
    }
  }
  const shared = entry;
  shared.listeners.add(listener);
  if (Date.now() - shared.attemptedAt < LIVE_EXTENDED_INTERVAL_MS && shared.value !== undefined && marketProxyAccess.canRequest()) {
    queueMicrotask(() => { if (shared.listeners.has(listener) && marketProxyAccess.canRequest()) listener(shared.value ?? null); });
  }
  shared.stop ??= watchLiveExtendedQuote(symbol, value => {
    shared.value = value;
    for (const notify of shared.listeners) notify(value);
  }, {
    lastAttemptAtMs: () => shared.attemptedAt,
    fetchQuote: async (value, signal) => {
      if (!marketProxyAccess.canRequest()) return null;
      shared.attemptedAt = Date.now();
      return fetchLiveExtendedQuote(value, { signal });
    },
  });
  return () => {
    shared.listeners.delete(listener);
    if (shared.listeners.size) return;
    shared.stop?.();
    shared.stop = undefined;
  };
}
