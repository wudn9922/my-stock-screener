/** Exact-date, single-attempt TWSE daily P/E evidence; an empty report is not today's data. */
import { taipeiBuildDate } from './taiwan-valuation-history';
import { parsePositiveNumber, taiwanDateToIso, type TaiwanPeRow, type ValuationRecord } from './valuation';

export const TWSE_DATED_FIXTURE = 'BWIBBU_d.json';

export function twseDatedReportUrl(date: string): string {
  return `https://www.twse.com.tw/exchangeReport/BWIBBU_d?response=json&date=${date.replaceAll('-', '')}&selectType=ALL`;
}

export function twseDatedReportDay(now: number): string | null {
  const local = new Date(now + 8 * 60 * 60 * 1000);
  const weekday = local.getUTCDay();
  const minutes = local.getUTCHours() * 60 + local.getUTCMinutes();
  return weekday !== 0 && weekday !== 6 && minutes >= 13 * 60 + 30 ? taipeiBuildDate(now) : null;
}

type DatedClose = { close: number; date: string };

export function parseTwseDatedReport(raw: unknown, requestedDay: string) {
  if (!raw || typeof raw !== 'object') return null;
  const { stat, date, fields, data, total } = raw as {
    stat?: unknown; date?: unknown; fields?: unknown; data?: unknown; total?: unknown;
  };
  if (stat !== 'OK' || typeof date !== 'string' || taiwanDateToIso(date) !== requestedDay
    || !Array.isArray(fields) || !Array.isArray(data) || !data.length || Number(total) !== data.length) return null;
  const code = fields.indexOf('證券代號'), peIndex = fields.indexOf('本益比'), closeIndex = fields.indexOf('收盤價');
  if ([code, peIndex, closeIndex].some(index => index < 0)) return null;
  const pe: TaiwanPeRow[] = [];
  const close = new Map<string, DatedClose>();
  const seen = new Set<string>();
  for (const entry of data) {
    if (!Array.isArray(entry) || entry.length !== fields.length) return null;
    const symbol = String(entry[code] ?? '').trim();
    if (!/^[0-9]{4}$/.test(symbol)) continue; // Match the existing OpenAPI universe.
    if (seen.has(symbol)) return null;
    seen.add(symbol);
    const price = parsePositiveNumber(String(entry[closeIndex] ?? ''));
    pe.push({ code: symbol, date: requestedDay, pe: parsePositiveNumber(String(entry[peIndex] ?? '')) });
    if (price !== null) close.set(symbol, { close: price, date: requestedDay });
  }
  return { pe, close };
}

function newest(dates: readonly (string | null)[], today: string): string | null {
  return dates.filter((date): date is string => !!date && date <= today).sort().at(-1) ?? null;
}

/** Newest session carried by at least `minimum` records; a stray row cannot define the file's day. */
function newestCovered(dates: readonly (string | null)[], today: string, minimum: number): string | null {
  const counts = new Map<string, number>();
  for (const date of dates) if (date && date <= today) counts.set(date, (counts.get(date) ?? 0) + 1);
  return [...counts].filter(([, count]) => count >= minimum).map(([date]) => date).sort().at(-1) ?? null;
}

export async function chooseTwsePe(
  openApi: readonly TaiwanPeRow[], previous: Readonly<Record<string, ValuationRecord>>,
  now: number, minimum: number, fetchDated: (day: string) => Promise<unknown>,
) {
  const today = taipeiBuildDate(now);
  const openDay = newest(openApi.map(row => row.date), today);
  const previousDay = newestCovered(Object.values(previous).map(record => record.asOf), today, minimum);
  const latestOpenRows = openApi.filter(row => row.date === openDay && !!openDay);
  const previousRows = Object.values(previous).filter(record => record.asOf === previousDay && !!previousDay);
  const positiveRows = (rows: readonly TaiwanPeRow[]) => rows.filter(row => row.pe !== null).length;
  // A one-row preview is not a complete update. Scope the candidate to exactly
  // one observed session and preserve the exchange's existing usable-row floor.
  const required = Math.max(minimum, Math.ceil(.85 * Math.max(
    latestOpenRows.length, previousRows.length,
  )));
  const target = twseDatedReportDay(now);
  const candidateNeeded = target && !(openDay === target && latestOpenRows.length >= required && positiveRows(latestOpenRows) >= minimum)
    && !(previousDay === target && previousRows.length >= required);
  if (candidateNeeded) {
    try {
      const dated = parseTwseDatedReport(await fetchDated(target), target);
      if (dated && dated.pe.length >= required && positiveRows(dated.pe) >= minimum) {
        return { ...dated, date: target, source: 'TWSE dated' as const };
      }
    } catch (error) {
      console.log(`::warning::TWSE dated valuation ${target} unavailable: ${error instanceof Error ? error.message : String(error)}`);
    }
  }
  if (previousDay && (!openDay || previousDay > openDay || latestOpenRows.length < required)) {
    return { pe: [], date: previousDay, source: 'retained' as const };
  }
  // Keep listed rows dated before the session (e.g. a suspended stock) under their own date.
  const earlierRows = openApi.filter(row => !!row.date && !!openDay && row.date < openDay);
  return { pe: [...latestOpenRows, ...earlierRows], date: openDay, source: 'TWSE OpenAPI' as const };
}
