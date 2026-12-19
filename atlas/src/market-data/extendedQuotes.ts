import { z } from "zod";
import { reportUrl } from "../report/loadReport";
import type { Quote } from './MarketDataProvider';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, sessionDate } from './MarketProfile';
export interface ExtendedPrice {
  price: number;
  asOf: number;
  source?: string;
  /** A changing Yahoo extended minute bar without volume is a reference, not a verified print. */
  indicative?: true;
}
const slot = z.object({
  status: z.enum(["ok", "stale", "unavailable"]),
  price: z.number().positive().finite().nullable().optional(),
  asOf: z.string().datetime({ offset: true }).nullable().optional(),
  reason: z.string().nullable().optional(),
});
const schema = z.object({
  version: z.literal(1),
  symbol: z.string(),
  checkedAt: z.string(),
  source: z.string(),
  pre: slot,
  post: slot,
});
export type ExtendedSnapshot = z.infer<typeof schema>;
export async function fetchExtendedQuotes(
  symbol: string,
  signal?: AbortSignal,
): Promise<ExtendedSnapshot> {
  if (!/^[A-Z][A-Z0-9.-]{0,14}$/.test(symbol)) throw new Error("非美股代號");
  const response = await fetch(
    new URL(`extended-quotes/${encodeURIComponent(symbol)}.json`, reportUrl()),
    { cache: "no-cache", signal },
  );
  if (!response.ok)
    throw new Error(
      response.status === 404
        ? "此股票尚未收錄延長時段快照"
        : `延長時段快照載入失敗（HTTP ${response.status}）`,
    );
  const value = schema.parse(await response.json());
  if (value.symbol !== symbol) throw new Error("快照代號不符");
  return value;
}

// Shared only within this page. Mounting a row/header does not add a polling loop.
export const EXTENDED_SNAPSHOT_INTERVAL_MS = 300_000;
const snapshots = new Map<string, { expires: number; value: Promise<ExtendedSnapshot> }>();
export function loadExtendedSnapshot(symbol: string, retry = false): Promise<ExtendedSnapshot> {
  const cached = snapshots.get(symbol);
  if (!retry && cached && cached.expires > Date.now()) return cached.value;
  const value = fetchExtendedQuotes(symbol);
  snapshots.set(symbol, { expires: Date.now() + EXTENDED_SNAPSHOT_INTERVAL_MS, value });
  if (snapshots.size > 256) snapshots.delete(snapshots.keys().next().value!);
  void value.catch(() => { if (snapshots.get(symbol)?.value === value) snapshots.delete(symbol); });
  return value;
}

/** A regular-session observation later than an extended trade supersedes it (e.g. a trade from a past session). */
export const EXTENDED_SUPERSEDED_AFTER_SECONDS = 300;
export function extendedSuperseded(value: ExtendedPrice, quote: Quote | null | undefined, symbol: string): boolean {
  return quote?.symbol === symbol && Number.isFinite(quote.asOf) && quote.asOf > 0
    && quote.asOf > value.asOf + EXTENDED_SUPERSEDED_AFTER_SECONDS;
}

const REFRESH_EVENT = 'atlas:extended-refresh';
/** Ask mounted extended-quote views for `symbol` to bypass the shared cache once. */
export function requestExtendedRefresh(symbol: string): void {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(REFRESH_EVENT, { detail: symbol }));
}
export function onExtendedRefresh(symbol: string, listener: () => void): () => void {
  if (typeof window === 'undefined') return () => undefined;
  const handle = (event: Event) => { if ((event as CustomEvent<string>).detail === symbol) listener(); };
  window.addEventListener(REFRESH_EVENT, handle);
  return () => window.removeEventListener(REFRESH_EVENT, handle);
}

export interface SelectedExtendedPrice extends ExtendedPrice {
  mode: 'pre' | 'post';
  changePercent?: number;
}
type SessionCalendar = Pick<MarketCalendarStore, 'session' | 'recentSessions'>;
const noClosures: ReadonlySet<string> = new Set();

function regularClosePercent(symbol: string, quotes: readonly (Quote | null | undefined)[], mode: 'pre' | 'post',
  value: ExtendedPrice, calendar: SessionCalendar): number | undefined {
  const market = getMarketProfile(symbol);
  if (market.market !== 'US') return;

  const tradeDay = sessionDate(value.asOf, market);
  const tradeSession = calendar.session(market, value.asOf * 1000);
  if (!tradeSession) return; // Without the calendar we cannot rule out a holiday/early close.
  if (mode === 'pre' ? value.asOf >= tradeSession.open : value.asOf < tradeSession.close) return;

  const expectedDay = mode === 'post' ? tradeDay : calendar.recentSessions('US', tradeDay, 2, noClosures).at(-2);
  if (!expectedDay) return;
  let finalPrint: Quote['regularSessionPrint'];
  for (const quote of quotes) {
    const print = quote?.regularSessionPrint;
    if (quote?.symbol !== symbol || quote.dataState === 'simulated' || !print
      || !Number.isFinite(print.price) || print.price <= 0
      || !Number.isFinite(print.asOf) || print.asOf <= 0 || print.asOf > value.asOf
      || sessionDate(print.asOf, market) !== expectedDay || (finalPrint && print.asOf <= finalPrint.asOf)) continue;
    const regularSession = calendar.session(market, print.asOf * 1000);
    // The market feed gives late closing prints a 15-minute window. A price
    // before the exchange's close or an evening timestamp cannot be the close.
    if (!regularSession || print.asOf < regularSession.close || print.asOf > regularSession.close + 15 * 60) continue;
    finalPrint = print;
  }
  return finalPrint ? (value.price / finalPrint.price - 1) * 100 : undefined;
}

/** Live Yahoo extended trades of one symbol (liveExtendedQuotes.ts), keyed by session. */
export type LiveExtendedPrices = { symbol: string } & Partial<Record<'pre' | 'post', ExtendedPrice>>;
const validExtended = (value: ExtendedPrice | undefined, now: number): value is ExtendedPrice =>
  !!value && Number.isFinite(value.price) && value.price > 0 && Number.isFinite(value.asOf) && value.asOf > 0 && value.asOf <= now + 300;
/** The newer valid Yahoo observation of a session: the live 1-minute poll or the chart quote's meta. */
export function inlineExtended(symbol: string, mode: 'pre' | 'post', quote: Quote | null | undefined, live?: LiveExtendedPrices | null, now = Date.now() / 1000): ExtendedPrice | undefined {
  const candidates = [live?.symbol === symbol ? live[mode] : undefined, quote?.symbol === symbol ? quote.extended?.[mode] : undefined]
    .filter((value): value is ExtendedPrice => validExtended(value, now));
  return candidates.sort((a, b) => b.asOf - a.asOf || Number(!!a.indicative) - Number(!!b.indicative))[0];
}
/**
 * Reject invalid/future observations before choosing the freshest source, then freshest session.
 * `live` (the open chart's once-a-minute Yahoo poll) competes with the chart quote and the snapshot
 * by trade time; without it, or when it failed, the snapshot still applies with the same stale rule.
 * `closeQuotes` are extra quotes that may carry the matched New York regular close for the percent.
 */
export function selectExtendedQuote(symbol: string, quote: Quote | null | undefined, snapshot?: ExtendedSnapshot,
  now = Date.now() / 1000, { calendar = marketCalendar, closeQuotes = [], live, dailyDate, notBefore }: {
    dailyDate?: string | null; notBefore?: number; calendar?: SessionCalendar; closeQuotes?: readonly (Quote | null | undefined)[]; live?: LiveExtendedPrices | null;
  } = {}): SelectedExtendedPrice | undefined {
  const valid = (value: ExtendedPrice | undefined): value is ExtendedPrice => validExtended(value, now);
  const values: SelectedExtendedPrice[] = [];
  for (const mode of ['pre', 'post'] as const) {
    const inline = inlineExtended(symbol, mode, quote, live, now);
    const slot = snapshot?.symbol === symbol ? snapshot[mode] : undefined;
    const recorded = slot?.status !== 'unavailable' && slot?.price && slot.asOf ? { price: slot.price, asOf: Date.parse(slot.asOf) / 1000, source: snapshot?.source } : undefined;
    const value = valid(inline) && (!valid(recorded) || inline.asOf > recorded.asOf || (inline.asOf === recorded.asOf && !inline.indicative))
      ? { ...inline, source: 'Yahoo 延遲行情' } : valid(recorded) ? recorded : undefined;
    if (!value || (notBefore !== undefined && value.asOf < notBefore) || extendedSuperseded(value, quote, symbol)) continue;
    // A daily bar is date evidence even without a regular print. Compare venue dates,
    // not UTC: a 19:59 New York trade in December falls on the next UTC day.
    if (dailyDate && sessionDate(value.asOf, getMarketProfile(symbol)) < dailyDate) continue;
    const changePercent = regularClosePercent(symbol, [quote, ...closeQuotes], mode, value, calendar);
    values.push({ ...value, mode, ...(Number.isFinite(changePercent) ? { changePercent } : {}) });
  }
  return values.sort((a, b) => b.asOf - a.asOf)[0];
}
