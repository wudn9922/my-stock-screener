import { readFileSync } from 'node:fs';

export const marketCalendarSnapshot: typeof import('./market-calendar.json') =
  JSON.parse(readFileSync(new URL('./market-calendar.json', import.meta.url), 'utf8'));

export function calendarDateOffset(date: string, days: number) {
  return new Date(Date.parse(date + 'T00:00:00Z') + days * 86400_000).toISOString().slice(0, 10);
}

/** Use real sessions/closures from the existing exchange fixture, not a weekday approximation. */
export function marketCalendarWindow(day: string, historicalDays: number) {
  const validFrom = calendarDateOffset(day, -historicalDays);
  const snapshot = marketCalendarSnapshot;
  return { ...snapshot, validFrom, markets: Object.fromEntries(Object.entries(snapshot.markets).map(([market, part]) => [market, {
    ...part,
    sessions: Object.fromEntries(Object.entries(part.sessions).filter(([date]) => date >= validFrom)),
    holidays: part.holidays.filter(date => date >= validFrom),
    earlyCloses: part.earlyCloses.filter(date => date >= validFrom),
  }])) };
}
