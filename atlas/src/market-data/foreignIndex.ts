import { MAINLAND_INDEX_REGEX } from '../../../supabase/functions/_shared/mainlandIndices';
import { TAIWAN_INDEX_EXCHANGES } from './MarketProfile';

// World benchmarks supported by Atlas. These are exchange time zones, NOT trading calendars.
// The US/TW bar storage profile does not establish hours or currency for a foreign index.
const zones: Readonly<Record<string, string>> = {
  '^GDAXI': 'Europe/Berlin', '^FCHI': 'Europe/Paris', '^FTSE': 'Europe/London',
  '^N225': 'Asia/Tokyo', '^KS11': 'Asia/Seoul', '^HSI': 'Asia/Hong_Kong',
  '^AXJO': 'Australia/Sydney', '^BSESN': 'Asia/Kolkata', '^BVSP': 'America/Sao_Paulo',
  '^GSPTSE': 'America/Toronto', '^STOXX50E': 'Europe/Zurich',
};
export function indexZone(symbol = ''): string | undefined {
  return MAINLAND_INDEX_REGEX.test(symbol) ? 'Asia/Shanghai' : zones[symbol];
}
export interface IndexObservation {
  currency?: string;
  asOf?: number; // a source-reported print, never the timestamp of a daily bar
  regular?: { start: number; end: number };
}
const timestamp = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n > 0 && n <= 8.64e12;
const day = (time: number, timezone: string) => new Intl.DateTimeFormat('en-CA', {
  timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit',
}).format(time * 1000);
// Global archive daily rows encode a venue date at UTC midnight; native Yahoo
// daily rows are session instants (Sydney can open on the prior UTC date).
export function foreignIndexDailyDate(symbol: string, time?: number) {
  const zone = indexZone(symbol);
  return zone && timestamp(time) ? day(time, time % 86400 === 0 ? 'UTC' : zone) : null;
}

export function foreignIndexPrintDate(symbol: string, observation?: IndexObservation) {
  const zone = indexZone(symbol);
  return zone && timestamp(observation?.asOf) ? day(observation.asOf, zone) : null;
}

export function observeIndex(symbol: string, meta: {
  currency?: string; regularMarketTime?: number; exchangeTimezoneName?: string;
  currentTradingPeriod?: { regular: { start: number; end: number } };
}, retrievedAt: number): IndexObservation | undefined {
  const zone = indexZone(symbol);
  if (!zone) return undefined;
  const regular = meta.currentTradingPeriod?.regular;
  const valid = regular && meta.exchangeTimezoneName === zone && timestamp(regular.start) && timestamp(regular.end) && regular.start < regular.end
    && regular.end - regular.start < 86400 && day(regular.start, zone) === day(regular.end, zone)
    && day(regular.start, zone) === day(retrievedAt, zone);
  return {
    ...(meta.currency && /^[A-Z]{3}$/.test(meta.currency) ? { currency: meta.currency } : {}),
    ...(timestamp(meta.regularMarketTime) && meta.regularMarketTime <= retrievedAt + 300 ? { asOf: meta.regularMarketTime } : {}),
    ...(valid ? { regular } : {}),
  };
}
export function indexUnit(symbol: string, observation?: IndexObservation) {
  // Exchange currency still applies to the feed, not to the index level displayed on the chart.
  if (Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)) return '指數點';
  if (!indexZone(symbol)) return undefined;
  return observation?.currency && /^[A-Z]{3}$/.test(observation.currency) ? `指數點（${observation.currency}）` : '指數點';
}
export function indexStatus(symbol: string, observation: IndexObservation | undefined, now: number) {
  const zone = indexZone(symbol);
  if (!zone) return undefined;
  const regular = observation?.regular;
  const time = observation?.asOf;
  let status = '交易時段未確認';
  if (regular && timestamp(regular.start) && timestamp(regular.end) && regular.start < regular.end
      && regular.end - regular.start < 86400 && day(regular.start, zone) === day(regular.end, zone) && day(regular.start, zone) === day(now, zone)) {
    status = now >= regular.end ? '已收盤' : now >= regular.start ? '盤中（延遲）' : '尚未開盤';
  }
  const stamp = timestamp(time) && time <= now + 300 ? new Intl.DateTimeFormat('zh-TW', {
    timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(time * 1000).replace(/[,\s]+/g, ' ') + ' 台北' : '—';
  return `${status} · 指數報價 ${stamp}`;
}

const asiaCloseMinutes: Readonly<Record<string, number>> = {
  'Asia/Tokyo': 15 * 60 + 30, 'Asia/Seoul': 15 * 60 + 30, 'Asia/Shanghai': 15 * 60,
  'Asia/Hong_Kong': 16 * 60 + 10, 'Australia/Sydney': 16 * 60 + 10,
};

const hongKong = 'Asia/Hong_Kong';
const sydney = 'Australia/Sydney';
// ASX cash-market calendars, not ASX 24 derivatives. The exchange publishes the
// last business day before Christmas and year-end separately for each year.
// https://www.asx.com.au/markets/market-resources/trading-hours-calendar/cash-market-trading-hours/trading-calendar
const asxEarlyCloseDays: ReadonlySet<string> = new Set([
  '2026-12-24', '2026-12-31', '2027-12-24', '2027-12-31',
]);
const asxYearEndClosures: ReadonlySet<string> = new Set([
  '2026-12-28', '2027-12-27', '2027-12-28',
]);

function asiaCloseOn(zone: string, date: string): number | null {
  const weekday = new Date(date + 'T00:00:00Z').getUTCDay();
  if (weekday === 0 || weekday === 6) return null;
  if (zone === hongKong || zone === sydney) {
    const monthDay = date.slice(5);
    if (monthDay === '12-25' || monthDay === '01-01') return null;
    if (zone === sydney) {
      if (asxYearEndClosures.has(date)) return null;
      if (asxEarlyCloseDays.has(date)) return 14 * 60 + 10;
    }
    // HKEX fixed holiday eves are half-days when traded. Wait for the end of
    // the random 12:08–12:10 closing auction, not the 12:00 continuous session.
    // https://www.hkex.com.hk/Services/Trading-hours-and-Severe-Weather-Arrangements/Trading-Hours/Securities-Market
    if (zone === hongKong && (monthDay === '12-24' || monthDay === '12-31')) return 12 * 60 + 10;
  }
  return asiaCloseMinutes[zone] ?? null;
}

export function supportsAsiaIndexClose(symbol: string): boolean {
  return Object.hasOwn(asiaCloseMinutes, indexZone(symbol) ?? '');
}

/** Only a source-stamped regular print in the venue's closing window is eligible.
 * Require the regular closing boundary, not a lunch break or pre-auction stamp.
 * When metadata is already for the next day, a matching actual daily candle is
 * required; a report value, stale receipt, or guessed bar is never appended.
 */
export function completedAsiaIndexDay(symbol: string, observation: IndexObservation | undefined,
  time: number, price: number, last: { time: number; close: number } | undefined): string | null {
  const zone = indexZone(symbol), stamp = observation?.asOf;
  if (!zone || !Object.hasOwn(asiaCloseMinutes, zone) || stamp !== time || !timestamp(stamp) ||
      !Number.isFinite(price) || price <= 0) return null;
  const asOf = foreignIndexPrintDate(symbol, observation);
  if (!asOf) return null;
  const scheduledClose = asiaCloseOn(zone, asOf);
  if (scheduledClose === null) return null;
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: zone, hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
  }).formatToParts(stamp * 1000);
  const clock = (type: 'hour' | 'minute' | 'second') => Number(parts.find(part => part.type === type)?.value);
  const elapsed = clock('hour') * 3600 + clock('minute') * 60 + clock('second');
  const venueClose = scheduledClose * 60;
  if (elapsed < venueClose || elapsed > venueClose + 900) return null;
  const regular = observation?.regular;
  if (regular && timestamp(regular.start) && timestamp(regular.end) && regular.start < regular.end &&
      foreignIndexPrintDate(symbol, { asOf: regular.start }) === asOf &&
      foreignIndexPrintDate(symbol, { asOf: regular.end }) === asOf) {
    // A same-session calendar contradiction (the feed still has regular
    // trading ahead) can't be turned into final evidence by a forming day bar.
    if (stamp < regular.end) return null;
    if (stamp <= regular.end + 900) return asOf;
  }
  return last && last.close === price && foreignIndexDailyDate(symbol, last.time) === asOf ? asOf : null;
}
