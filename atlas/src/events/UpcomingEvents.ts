import { z } from 'zod';
import { reportUrl } from '../report/loadReport';

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/).refine(d => {
  const t = Date.parse(d);
  return Number.isFinite(t) && new Date(t).toISOString().slice(0, 10) === d;
});
const nonnegative = z.number().finite().nonnegative();
const eventSchema = z.object({
  symbol: z.string().regex(/^[A-Z0-9^][A-Z0-9.^=-]{0,31}$/).nullable(),
  market: z.enum(['TW', 'US']),
  kind: z.enum(['earnings', 'stock-dividend', 'cash-dividend', 'disposal-start', 'disposal-end', 'notice', 'holiday', 'early-close', 'fomc']),
  date: day, startsAt: z.string().datetime({ offset: true }).optional(), detail: z.string(), source: z.string(),
}).refine(row => (row.symbol === null) === ['holiday', 'early-close', 'fomc'].includes(row.kind));
const sourceUpdate = z.discriminatedUnion('status', [
  z.object({ status: z.literal('retained'), through: day }),
  z.object({ status: z.literal('unavailable') }),
]);
const moveSchema = z.object({
  samples: z.number().int().min(0).max(8), gapPct: nonnegative.nullable(), dayPct: nonnegative.nullable(),
  first: day.nullable(), last: day.nullable(),
}).refine(row => row.samples === 0
  ? row.gapPct === null && row.dayPct === null && row.first === null && row.last === null
  : row.gapPct !== null && row.dayPct !== null && row.first !== null && row.last !== null && row.first <= row.last);
export const upcomingEventsSchema = z.object({
  version: z.literal(1), generatedAt: z.string().refine(s => Number.isFinite(Date.parse(s))),
  coverage: z.object({
    earnings: nonnegative, alerts: nonnegative, dividends: nonnegative, cashDividends: nonnegative,
    retainedAlertHistories: nonnegative.int().optional(),
  }),
  retainedAlertHistoryThrough: day.optional(),
  alertSourceUpdates: z.object({ 'TWO:notice': sourceUpdate.optional(), 'TWO:disposal': sourceUpdate.optional() }).optional(),
  events: z.array(eventSchema), moves: z.record(z.string(), moveSchema),
});
export type UpcomingEvents = z.infer<typeof upcomingEventsSchema>;
export type UpcomingEvent = z.infer<typeof eventSchema>;
export const EVENTS_UNAVAILABLE = '事件資料暫時無法載入';

/** This is a separate receipt: never mistake a CDN's older warning for the current report. */
export async function retainedEventsStamp(signal: AbortSignal): Promise<string | null> {
  try {
    const response = await fetch(new URL('upcoming-events-status.json', reportUrl()), { signal, cache: 'no-cache' });
    if (!response.ok) return null;
    const result = z.object({
      version: z.literal(1), status: z.literal('kept'),
      checkedAt: z.string().datetime({ offset: true }), artifactGeneratedAt: z.string().datetime({ offset: true }),
    }).safeParse(await response.json());
    if (!result.success) return null;
    const { checkedAt, artifactGeneratedAt } = result.data;
    return Date.parse(artifactGeneratedAt) <= Date.parse(checkedAt) && Date.parse(checkedAt) <= Date.now() + 300000
      ? artifactGeneratedAt : null;
  } catch {
    return null; // A missing receipt must not block the independently validated event file.
  }
}

export async function fetchUpcomingEvents(signal?: AbortSignal): Promise<UpcomingEvents> {
  const response = await fetch(new URL('upcoming-events.json', reportUrl()), { signal, cache: 'no-cache' });
  if (!response.ok) throw new Error(EVENTS_UNAVAILABLE);
  const data = upcomingEventsSchema.parse(await response.json());
  const age = Date.now() - Date.parse(data.generatedAt);
  if (age < -300000 || age > 4 * 86400000) throw new Error(EVENTS_UNAVAILABLE);
  return data;
}
const zones = { TW: 'Asia/Taipei', US: 'America/New_York' } as const;
function localDate(now: number, market: 'TW' | 'US') {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: zones[market], year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
}
/** The build time as a Taiwan calendar date: "2026-12-02T17:27:59+00:00" → "2026-12-03". */
export function generatedDateTaipei(generatedAt: string): string {
  const time = Date.parse(generatedAt);
  return Number.isFinite(time) ? localDate(time, 'TW') : generatedAt.slice(0, 10);
}

export function fomcSource(row: UpcomingEvent): string | undefined {
  if (row.kind !== 'fomc') return;
  try {
    const url = new URL(row.source);
    if (url.origin === 'https://www.federalreserve.gov' && !url.username && !url.password) return url.href;
  } catch { /* A plain source label remains text. */ }
}
export function fomcTime(row: UpcomingEvent): string | undefined {
  if (!row.startsAt || !fomcSource(row) || row.market !== 'US') return;
  const t = Date.parse(row.startsAt);
  if (!Number.isFinite(t) || localDate(t, 'US') !== row.date) return;
  const format = (zone: 'US' | 'TW') => new Intl.DateTimeFormat('sv-SE', {
    timeZone: zones[zone], year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(t);
  return `台北 ${format('TW')} · 美東 ${format('US')}`;
}

export function eventDayLabel(row: UpcomingEvent & { days: number }) {
  const relative = row.days === 0 ? '今天' : row.days === 1 ? '明天' : row.days + ' 天後';
  return row.market === 'US' && !fomcTime(row) ? '美東 ' + relative : relative;
}

export function groupUpcomingEvents(events: readonly UpcomingEvent[], symbols: readonly string[], now: number) {
  const keys = new Set(symbols.map(s => s.trim().toUpperCase()));
  const groups = new Map<string, (UpcomingEvent & { days: number })[]>();
  const seen = new Set<string>();
  for (const row of events) {
    if (row.symbol !== null && !keys.has(row.symbol)) continue;
    const taipei = row.startsAt && fomcTime(row) !== undefined;
    const date = taipei ? localDate(Date.parse(row.startsAt!), 'TW') : row.date;
    const days = Math.round((Date.parse(date) - Date.parse(localDate(now, taipei ? 'TW' : row.market))) / 86400000);
    if (days < 0 || days > 14) continue;
    const key = JSON.stringify([row.date, row.market, row.symbol, row.kind, row.detail]);
    if (seen.has(key)) continue;
    seen.add(key);
    const group = groups.get(date) ?? [];
    group.push({ ...row, days });
    groups.set(date, group);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([date, rows]) => ({ date, rows }));
}
