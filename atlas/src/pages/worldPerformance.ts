import { formatPercent } from '../ui/format';
import { usesWesternClose, worldWesternClose } from './worldWesternClose';
import { hasWorldDailyReference, TINY_WORLD_MOVE, watchRoundedIndex } from './worldDailyReference';
import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone, previousSydneySession } from '../market-data/foreignIndex';
import type { LiveDaily } from '../market-data/LiveQuotes';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { calendarDate, getMarketProfile, marketDateTime, TAIWAN_INDEX_EXCHANGES } from '../market-data/MarketProfile';

/**
 * Pure performance math for the world-index comparison page. Bars are daily, sorted by time
 * (Unix seconds); calendars differ per market and may contain holidays or missing sessions.
 */
export interface CloseBar {
  time: number;
  close: number;
}
export const WINDOWS = ['1M', '3M', '6M', 'YTD', '1Y'] as const;
export type PerformanceWindow = (typeof WINDOWS)[number];
export type ReturnPeriod = '1D' | '1W' | '1M' | 'YTD';

const DAY = 86400;
/** Half of a "2026/09" axis label plus a small margin, in CSS pixels. */
const FIRST_LABEL_ROOM = 40;

/**
 * Bar range of the comparison chart. The lines start just far enough from the left edge to keep the
 * first month label whole: a fixed width, so a wide screen does not turn it into an empty strip.
 */
export function overlayRange(bars: number, plotWidth: number): { from: number; to: number } {
  const right = Math.ceil(bars * 0.06);
  const most = Math.ceil(bars * 0.16);
  const left = plotWidth > FIRST_LABEL_ROOM
    ? Math.ceil((FIRST_LABEL_ROOM * (bars - 1 + right)) / (plotWidth - FIRST_LABEL_ROOM))
    : most;
  return { from: -Math.max(1, Math.min(most, left)), to: bars - 1 + right };
}

function utcDate(time: number) {
  return new Date(time * 1000);
}

/** Subtracts calendar months in UTC, clamping to the month's last day (Mar 31 − 1M → Feb 28/29). */
export function minusMonths(time: number, months: number): number {
  const date = utcDate(time);
  const year = date.getUTCFullYear();
  const month = date.getUTCMonth() - months;
  const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return (
    Date.UTC(
      year,
      month,
      Math.min(date.getUTCDate(), lastDay),
      date.getUTCHours(),
      date.getUTCMinutes(),
      date.getUTCSeconds(),
    ) / 1000
  );
}

export function yearStart(time: number): number {
  return Date.UTC(utcDate(time).getUTCFullYear(), 0, 1) / 1000;
}

/** Start of a comparison window, anchored at the latest bar time. */
export function windowStart(window: PerformanceWindow, latest: number): number {
  switch (window) {
    case '1M':
      return minusMonths(latest, 1);
    case '3M':
      return minusMonths(latest, 3);
    case '6M':
      return minusMonths(latest, 6);
    case '1Y':
      return minusMonths(latest, 12);
    case 'YTD':
      return yearStart(latest);
  }
}

function validBars(bars: readonly CloseBar[]): CloseBar[] {
  return bars.filter((bar) => Number.isFinite(bar.time) && Number.isFinite(bar.close) && bar.close > 0);
}

/** Last bar at or before `time`, or null. */
export function closeAtOrBefore(bars: readonly CloseBar[], time: number): CloseBar | null {
  let lo = 0,
    hi = bars.length - 1,
    found: CloseBar | null = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (bars[mid]!.time <= time) {
      found = bars[mid]!;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return found;
}

/**
 * Rebases closes to 0 % at the base close: the last close at or before the window start (so a
 * window starting on a holiday uses the previous session), or the first bar inside the window when
 * the history starts later. Returns [] when there is no usable bar.
 */
export function rebase(bars: readonly CloseBar[], start: number): { time: number; value: number }[] {
  const clean = validBars(bars);
  if (!clean.length) return [];
  const base = closeAtOrBefore(clean, start) ?? clean.find((bar) => bar.time >= start);
  if (!base) return [];
  return clean
    .filter((bar) => bar.time >= base.time)
    .map((bar) => ({ time: bar.time, value: (bar.close / base.close - 1) * 100 }));
}

/** Maximum distance between the requested reference date and the session actually used. */
const MAX_REFERENCE_GAP: Record<ReturnPeriod, number> = {
  '1D': 15 * DAY,
  '1W': 10 * DAY,
  '1M': 15 * DAY,
  YTD: 31 * DAY,
};

/**
 * Percentage return over a period, measured from the reference close:
 * 1D – previous session; 1W/1M – last close at or before latest − 7 days / − 1 month;
 * YTD – last close of the previous calendar year (e.g. Dec 30 when Dec 31 was a holiday).
 * Returns null when the history does not reach the reference or the gap is implausibly large.
 */
export function periodReturn(bars: readonly CloseBar[], period: ReturnPeriod): number | null {
  const clean = validBars(bars);
  const last = clean.at(-1);
  if (!last) return null;
  let reference: CloseBar | null;
  let target: number;
  if (period === '1D') {
    reference = clean.at(-2) ?? null;
    target = last.time - DAY;
  } else if (period === '1W') {
    target = last.time - 7 * DAY;
    reference = closeAtOrBefore(clean, target);
  } else if (period === '1M') {
    target = minusMonths(last.time, 1);
    reference = closeAtOrBefore(clean, target);
  } else {
    target = yearStart(last.time) - 1;
    reference = closeAtOrBefore(clean, target);
  }
  if (!reference || reference === last) return null;
  if (target - reference.time > MAX_REFERENCE_GAP[period]) return null;
  return (last.close / reference.close - 1) * 100;
}

type OhlcvTail = Pick<CloseBar, 'time' | 'close'> & Partial<{ open: number; high: number; low: number; volume: number }>;
/** Equal closes alone are valid. Repeated full OHLCV from distinct sessions is not a new observation. */
export function repeatedDailyCandle(previous?: OhlcvTail, latest?: OhlcvTail): boolean {
  if (!previous || !latest || previous.time >= latest.time) return false;
  return (['open', 'high', 'low', 'close', 'volume'] as const).every(key =>
    Number.isFinite(previous[key]) && previous[key] === latest[key]);
}

export function usesAsiaClose(symbol: string): boolean {
  return Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol) ||
    ['Asia/Tokyo', 'Asia/Seoul', 'Asia/Shanghai', 'Asia/Hong_Kong'].includes(indexZone(symbol) ?? '');
}

/** Select price and day return as a pair only when the source proves a final same-session print. */
export const usesWorldIndexClose = (symbol: string) => usesAsiaClose(symbol) || usesWesternClose(symbol);

export function worldClosedIndexQuote(symbol: string, minimumDay: string | null, live: LiveDaily | undefined, now = Date.now() / 1000,
  calendar: Pick<MarketCalendarStore, 'sessionForDate' | 'recentSessions'> = marketCalendar) {
  if (usesWesternClose(symbol) && live) {
    const western = worldWesternClose(symbol, live, now, calendar);
    return western && (!minimumDay || western.day >= minimumDay) ? western : null;
  }
  const quote = live?.quote;
  if (!usesAsiaClose(symbol) || !quote || !live || live.symbol !== symbol || quote.symbol !== symbol || quote.dataState === 'simulated' ||
      !Number.isFinite(new Date(live.retrievedAt * 1000).getTime()) || live.retrievedAt > now || !Number.isFinite(quote.asOf) || quote.asOf <= 0 ||
      quote.asOf > live.retrievedAt || quote.asOf > now || !Number.isFinite(new Date(quote.asOf * 1000).getTime()) ||
      !Number.isFinite(quote.price) || quote.price <= 0 ||
      !Number.isFinite(quote.changePercent)) return null;
  const officialTpexDay = symbol === '^TWOII' ? live.officialTpexCloseDay : undefined;
  if (officialTpexDay && officialTpexDay === calendarDate(quote.asOf, getMarketProfile(symbol)) && (!minimumDay || officialTpexDay >= minimumDay)) {
    return { day: officialTpexDay, last: quote.price, r1d: quote.changePercent, stamp: `收盤 ${officialTpexDay}`,
      asOf: quote.asOf, retrievedAt: live.retrievedAt, sourceDayOnly: true };
  }
  let day: string | null;
  if (Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)) {
    const profile = getMarketProfile(symbol);
    day = calendarDate(quote.asOf, profile);
    const end = marketDateTime(day, profile.sessionCloseMinutes, profile);
    const confirmed = quote.dataState === 'live' || quote.regularSessionPrint?.asOf === quote.asOf;
    if (!confirmed || quote.asOf < end || quote.asOf > end + 900) return null;
  } else {
    const observation = quote.indexObservation;
    const regular = observation?.regular;
    if (!observation || observation.asOf !== quote.asOf) return null;
    day = foreignIndexPrintDate(symbol, observation);
    if (!day) return null;
    const native = live.asiaCashDaily;
    // Yahoo may roll currentTradingPeriod to tomorrow or timestamp the official
    // final print more than 15 minutes after the auction. Only extend the old
    // window with an independently matching, native daily row for this cash index.
    const venue = symbol === '^N225' ? 'JP' : symbol === '^KS11' ? 'KR' : symbol === '^HSI' ? 'HK' : null;
    const session = venue ? calendar.sessionForDate(venue, day) : undefined;
    if (session === null) return null; // a known holiday
    const sourceEnd = regular && day === foreignIndexPrintDate(symbol, { asOf: regular.end }) ? regular.end : undefined;
    const end = Math.max(session?.close ?? 0, sourceEnd ?? 0);
    if (!end || quote.asOf < end) return null; // delayed intraday trades remain intraday
    const nativeFinal = native && venue === native.market && native.day === day &&
      native.time === quote.asOf && native.price === quote.price;
    // HKEX's closing auction matches at a random moment 8–10 minutes after the
    // regular session (including half days). An earlier auction indication is not final.
    if (venue === 'HK' && session && (quote.asOf < session.close + 480 || live.retrievedAt < session.close + 600)) return null;
    if (!nativeFinal && (!sourceEnd || quote.asOf > sourceEnd + 900)) return null;
  }
  if (!day || (minimumDay && day < minimumDay)) return null;
  return { day, last: quote.price, r1d: quote.changePercent, stamp: `收盤 ${day}`, asOf: quote.asOf, retrievedAt: live.retrievedAt };
}

/** A later retrieval of an older/incomplete market observation must not replace a verified print. */
export function latestConfirmedWorldIndexPrint(symbol: string, previous: LiveDaily | undefined, incoming: LiveDaily, now = Date.now() / 1000) {
  const next = worldClosedIndexQuote(symbol, null, incoming, now);
  if (!next) return previous;
  const last = worldClosedIndexQuote(symbol, null, previous, now);
  return !last || next.asOf > last.asOf || (next.asOf === last.asOf && next.retrievedAt > last.retrievedAt) ? incoming : previous;
}

export interface PerformanceRow {
  last: number | null;
  r1d: number | null;
  r1w: number | null;
  r1m: number | null;
  ytd: number | null;
  asOf: number | null;
  previous: CloseBar | null;
}

export function performanceRow(bars: readonly OhlcvTail[]): PerformanceRow {
  const clean = validBars(bars);
  const last = clean.at(-1);
  return {
    last: last?.close ?? null,
    r1d: periodReturn(clean, '1D'),
    r1w: periodReturn(clean, '1W'),
    r1m: periodReturn(clean, '1M'),
    ytd: periodReturn(clean, 'YTD'),
    asOf: last?.time ?? null,
    previous: clean.at(-2) ?? null,
  };
}

export function worldSessionDay(symbol: string, time: number | null | undefined) {
  if (time == null || !Number.isFinite(utcDate(time).getTime())) return null;
  return foreignIndexDailyDate(symbol, time) ?? utcDate(time).toISOString().slice(0, 10);
}

/** Extend comparison closes only, not the provider's OHLCV history. Use the same
 * session-relative daily timestamp as the loaded bars for calendar windows. */
export function withWorldConfirmedClose(symbol: string, bars: readonly CloseBar[], final: ReturnType<typeof worldClosedIndexQuote>) {
  const last = validBars(bars).at(-1);
  const day = worldSessionDay(symbol, last?.time);
  if (!last || !day || !final || day > final.day || bars.at(-1) !== last) return bars;
  if (day === final.day) return last.close === final.last
    ? bars : [...bars.slice(0, -1), { time: last.time, close: final.last }];
  const sessionsApart = (Date.parse(final.day) - Date.parse(day)) / 1000;
  return [...bars, { time: last.time + sessionsApart, close: final.last }];
}

/** A newer archive may replace the report only with a bar from that exact session.
 * Unarchived history is eligible only when it is no older than the report. */
function worldDailyDay(report: { symbol?: string; asOf: string | null }, time: number | null | undefined, archiveDate?: string) {
  const day = worldSessionDay(report.symbol ?? '', time);
  if (!day) return null;
  const asOf = report.asOf;
  const reportDay = asOf && new Date(asOf).toJSON()?.slice(0, 10) === asOf ? asOf : null;
  if (archiveDate !== undefined) {
    if (!reportDay || day !== archiveDate || day <= reportDay) return null;
  } else if (reportDay && day < reportDay) {
    return null;
  }
  return day;
}

/** Permit a verified quote on the same session, but never supersede newer eligible daily data. */
export function worldCloseDayFloor(report: { symbol?: string; asOf: string | null }, perf: PerformanceRow | null, archiveDate?: string) {
  const dailyDay = worldDailyDay(report, perf?.asOf, archiveDate);
  return report.asOf && (!dailyDay || report.asOf > dailyDay) ? report.asOf : dailyDay;
}

function dailyStamp(report: { symbol?: string; asOf: string | null }, time: number | null | undefined, archiveDate?: string) {
  const day = worldDailyDay(report, time, archiveDate);
  return day ? '日 K ' + day : null;
}
function reportStamp(day: string | null) {
  return '日報 ' + (day || '日期不詳');
}

export function worldIndexClose(report: { close: number | null; asOf: string | null; symbol?: string }, perf: PerformanceRow | null, archiveDate?: string) {
  const stamp = dailyStamp(report, perf?.asOf, archiveDate);
  if (stamp && perf?.last != null && Number.isFinite(perf.last) && perf.last > 0) return { last: perf.last, stamp };
  return { last: report.close, stamp: report.close == null ? null : reportStamp(report.asOf) };
}

// A missing one-day history return falls back to the report, even when the price is from history.
export function worldIndexDayReturn(report: { symbol: string; asOf: string | null; close?: number | null; changePct: number | null },
  perf: PerformanceRow | null, archiveDate?: string, calendar: Pick<MarketCalendarStore, 'recentSessions'> = marketCalendar) {
  const dayStamp = dailyStamp(report, perf?.asOf, archiveDate);
  const verify = watchRoundedIndex(report.symbol);
  const proof = hasPerformanceReference(report.symbol, perf);
  if (dayStamp && perf?.r1d != null && Number.isFinite(perf.r1d)) {
    if (report.symbol === '^AXJO') {
      const day = worldSessionDay(report.symbol, perf.asOf);
      const preceding = day && previousSydneySession(calendar, day);
      if (!preceding || preceding !== worldSessionDay(report.symbol, perf.previous?.time)) return { r1d: null, dayStamp: null };
    }
    if (verify && Math.abs(perf.r1d) < TINY_WORLD_MOVE && !proof) return { r1d: null, dayStamp: null };
    return { r1d: perf.r1d, dayStamp };
  }
  // The legacy rounded zero is not proof of an unchanged close.
  if (verify && report.changePct === 0 && (!proof || worldSessionDay(report.symbol, perf?.asOf) !== report.asOf ||
      report.close == null || perf?.last == null || Math.abs(perf.last - report.close) >= 0.005))
    return { r1d: null, dayStamp: null };
  return { r1d: report.changePct, dayStamp: report.changePct == null ? null : reportStamp(report.asOf) };
}

function hasPerformanceReference(symbol: string, history: PerformanceRow | null) {
  return hasWorldDailyReference(symbol, worldSessionDay(symbol, history?.asOf),
    worldSessionDay(symbol, history?.previous?.time), history?.previous?.close ?? null);
}

/** Two old reports rounded their daily change to zero. Use refined precision only
 * when the durable archive agrees on the trading day and the reported close. */
export function worldRoundedDailyMove(report: { symbol: string; asOf: string | null; close: number | null; changePct: number | null },
  history: PerformanceRow | null, archiveDate: string | undefined, repeated: boolean) {
  const rate = history?.r1d;
  if (!watchRoundedIndex(report.symbol) || repeated || report.changePct !== 0 || !hasPerformanceReference(report.symbol, history) ||
      !report.asOf || archiveDate !== report.asOf || worldSessionDay(report.symbol, history?.asOf) !== archiveDate ||
      report.close === null || history?.last == null || Math.abs(history.last - report.close) >= 0.005 ||
      rate == null || !Number.isFinite(rate) || rate === 0 || Math.abs(rate) >= TINY_WORLD_MOVE) return null;
  return { r1d: rate, dayStamp: '日 K ' + archiveDate };
}

export function formatWorldDayMove(value: number | null) {
  if (Object.is(value, -0)) return '小跌（幅度未核）';
  if (value !== null && value !== 0 && Math.abs(value) < TINY_WORLD_MOVE) return value < 0 ? '小跌 <0.01%' : '小漲 <0.01%';
  return formatPercent(value);
}

export type SortKey = 'name' | 'last' | 'r1d' | 'r1w' | 'r1m' | 'ytd';

/** Sorts rows by a numeric/text key; missing values always sort last regardless of direction. */
export function sortRows<T extends { name: string } & Partial<Record<Exclude<SortKey, 'name'>, number | null>>>(
  rows: readonly T[],
  key: SortKey,
  direction: 'asc' | 'desc',
): T[] {
  const sign = direction === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    if (key === 'name') return sign * a.name.localeCompare(b.name, 'zh-Hant');
    const x = a[key] ?? null,
      y = b[key] ?? null;
    if (x === null && y === null) return 0;
    if (x === null) return 1;
    if (y === null) return -1;
    return sign * (x - y);
  });
}

/** Runs `task` over `items` with at most `limit` in flight; results keep input order. */
export async function mapWithConcurrency<T, R>(
  items: readonly T[],
  limit: number,
  task: (item: T, index: number) => Promise<R>,
): Promise<PromiseSettledResult<R>[]> {
  const results: PromiseSettledResult<R>[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      try {
        results[index] = { status: 'fulfilled', value: await task(items[index]!, index) };
      } catch (reason) {
        results[index] = { status: 'rejected', reason };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, items.length)) }, worker));
  return results;
}

/** The actual first/last trading dates of the rendered return line, never the requested anchor date. */
export function actualReturnRange(symbol: string, series: readonly { time: number; value: number }[]) {
  const first = series[0], last = series.at(-1);
  if (!first || !last) return null;
  const date = (time: number) => foreignIndexDailyDate(symbol, time) ?? calendarDate(time, getMarketProfile(symbol));
  return { start: date(first.time), through: date(last.time) };
}
