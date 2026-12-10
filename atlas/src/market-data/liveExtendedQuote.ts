import { marketCalendar, type CalendarSession, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, sessionDate } from './MarketProfile';
import type { SelectedExtendedPrice } from './extendedQuotes';

type Calendar = Pick<MarketCalendarStore, 'session' | 'sessionForDate' | 'recentSessions'>;
export interface ExtendedWindow { mode: 'pre' | 'post'; start: number; end: number; regular: CalendarSession }
const closures: ReadonlySet<string> = new Set();
const us = getMarketProfile('NVDA');
export const usTicker = (symbol: string) => /^[A-Z][A-Z0-9]{0,6}(?:[.-][A-Z0-9]{1,2})?$/.test(symbol);

/** Epochs from the published exchange calendar, never hardcoded NY wall-clock hours. */
export function extendedWindow(now: number, calendar: Calendar = marketCalendar): ExtendedWindow | undefined {
  const regular = calendar.session(us, now * 1000);
  if (!regular) return;
  if (now >= regular.open - 19_800 && now < regular.open) return { mode: 'pre', start: regular.open - 19_800, end: regular.open, regular };
  if (now >= regular.close && now < regular.close + 14_400) return { mode:'post', start:regular.close, end:regular.close + 14_400, regular };
}

/** A named regular-market print is a close only on the expected exchange date and in its closing window. */
export function verifiedRegularClose(mode: 'pre' | 'post', trade: number, price: unknown, print: unknown, calendar: Calendar): number | undefined {
  if (typeof price !== 'number' || !Number.isFinite(price) || price <= 0 ||
    typeof print !== 'number' || !Number.isSafeInteger(print) || print <= 0 || print > trade) return;
  const day = sessionDate(trade, us);
  const expected = mode === 'post' ? day : calendar.recentSessions('US', day, 2, closures).at(-2);
  if (!expected || sessionDate(print, us) !== expected) return;
  const session = calendar.sessionForDate('US', expected);
  return session && print >= session.close && print <= session.close + 900 ? price : undefined;
}

interface ChartRows {
  meta?: { symbol?: unknown; currency?: unknown; instrumentType?: unknown; exchangeTimezoneName?: unknown;
    dataGranularity?: unknown; regularMarketPrice?: unknown; regularMarketTime?: unknown;
    currentTradingPeriod?: { regular?: { start?: unknown; end?: unknown } } };
  timestamp?: unknown; indicators?: { quote?: { close?: unknown; volume?: unknown }[] };
}

/** null means a valid empty session. Malformed/wrong-instrument payloads are failures, eligible for snapshot fallback. */
export function readExtendedTrade(raw: unknown, symbol: string, window: ExtendedWindow, now: number, calendar: Calendar = marketCalendar): SelectedExtendedPrice | null {
  const chart = (raw as { chart?: { error?: unknown; result?: ChartRows[] } } | null)?.chart;
  const row = chart?.result?.[0], m = row?.meta, times = row?.timestamp;
  if (chart?.error || !m || m.symbol !== symbol || m.currency !== 'USD' || m.instrumentType !== 'EQUITY' ||
      m.exchangeTimezoneName !== 'America/New_York' || m.dataGranularity !== '1m') throw new Error('Invalid minute series');
  if (times === undefined || (Array.isArray(times) && !times.length)) return null;
  const q = row?.indicators?.quote?.[0], close = q?.close, volume = q?.volume;
  if (!Array.isArray(times) || !Array.isArray(close) || !Array.isArray(volume) || times.length !== close.length || times.length !== volume.length) throw new Error('Invalid minute columns');
  let best: SelectedExtendedPrice | null = null;
  for (let i = 0; i < times.length; i++) {
    const time: unknown = times[i], price: unknown = close[i], size: unknown = volume[i];
    if (typeof time !== 'number' || !Number.isSafeInteger(time) || time % 60 !== 0 || time < window.start || time >= window.end ||
      time > now || (best && time <= best.asOf) || typeof size !== 'number' || !Number.isFinite(size) || size <= 0 ||
      typeof price !== 'number' || !Number.isFinite(price) || price <= 0) continue;
    best = { mode: window.mode, price, asOf: time, source: 'Yahoo' };
  }
  if (best) {
    const regular = m.currentTradingPeriod?.regular;
    const basis = regular?.start === window.regular.open && regular.end === window.regular.close
      ? verifiedRegularClose(best.mode, best.asOf, m.regularMarketPrice, m.regularMarketTime, calendar) : undefined;
    if (basis !== undefined) best.changePercent = (best.price / basis - 1) * 100;
  }
  return best;
}
