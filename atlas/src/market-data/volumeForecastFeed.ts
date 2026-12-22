import type { BarResult } from './MarketDataProvider';
import { sessionDate, getMarketProfile, marketDateTime } from './MarketProfile';
import { yahooOrigin } from './YahooSource';
import type { VolumeEvidence } from './VolumeEstimator';

/** The receipt comes from the *native* chart response. Never infer the provider or last closed
 * bucket from a retrieval clock, unrelated realtime quote, adjusted daily volume, or UI label. */
export interface YahooVolumeReceipt {
  symbol: string;
  feed: 'yahoo-us-equity-native-5m';
  completedThrough: number;
  duplicateDates: string[];
}

const market = getMarketProfile('AAPL');
const ordinaryUs = /^[A-Z][A-Z0-9]{0,6}(?:[.-][A-Z0-9]{1,2})?$/;
export const isTwForecastSymbol = (symbol: string) => /^[1-9]\d{3}\.TWO?$/.test(symbol);
export const isForecastSymbol = (symbol: string) => isTwForecastSymbol(symbol) || ordinaryUs.test(symbol);

interface NativeDescription {
  symbol?: string; currency?: string; exchangeTimezoneName?: string; dataGranularity?: string; instrumentType?: string;
  regularMarketTime?: number; regularMarketPrice?: number;
}
export function yahooVolumeReceipt(
  symbol: string, meta: NativeDescription | undefined, times: readonly number[],
  quote: { open: readonly (number|null)[]; high: readonly (number|null)[]; low: readonly (number|null)[];
    close: readonly (number|null)[]; volume?: readonly (number|null)[] },
  bars: BarResult['bars'], asOf: number, recentSession?: BarResult['yahooVolumeSession'], matched?: BarResult['yahooVolumeReconciled'],
): YahooVolumeReceipt | undefined {
  if (!ordinaryUs.test(symbol) || meta?.symbol !== symbol || meta.currency !== 'USD' || meta.exchangeTimezoneName !== market.timezone
    || meta.instrumentType !== 'EQUITY' || meta.dataGranularity !== '5m') return;
  // Use exchange-local boundaries, with an epoch-day cache (US RTH never spans UTC midnight).
  const windows = new Map<number,{date:string;open:number;close:number}>();
  function window(t:number) {
    const key = Math.floor(t / 86400);
    let w = windows.get(key);
    if (!w) {
      const d = new Date(key * 86400000).toISOString().slice(0, 10);
      const open = marketDateTime(d, market.sessionOpenMinutes, market);
      w = {date:d, open, close:recentSession?.date === d ? recentSession.end : open + 78*300}; windows.set(key,w);
    }
    return w;
  }
  let through = 0;
  const seen = new Set<number>(), duplicateDates = new Set<string>();
  for (const t of times) {
    if (!Number.isSafeInteger(t) || t <= 0 || t > asOf) continue;
    const w = window(t);
    if (t < w.open || t >= w.close || (t - w.open) % 300) continue;
    if (seen.has(t)) duplicateDates.add(w.date);
    seen.add(t);
  }
  for (const b of bars) {
    if (b.time > asOf) continue;
    const w = window(b.time);
    // Seeing the next native bucket start (even if it's forming) closes its predecessors,
    // NOT that bucket. A faster provider's lastTrade.asOf is not a 5-minute volume watermark.
    if (b.time >= w.open && b.time < w.close && (b.time - w.open) % 300 === 0)
      through = Math.max(through, b.time);
  }
  if (matched && matched.symbol === symbol && matched.asOf <= asOf) through = Math.max(through, matched.asOf);
  // Some native charts end with a distinct flat, zero-volume official-close snapshot.
  // It is a sequence boundary, NEVER a 79th bucket. A daily quote by itself does not qualify.
  if (recentSession && asOf >= recentSession.end && meta.regularMarketTime === recentSession.end) {
    const i = times.indexOf(recentSession.end), p = quote.close[i];
    if (i >= 0 && i === times.lastIndexOf(recentSession.end) && p != null && p > 0 && quote.volume?.[i] === 0 && p === quote.open[i] && p === quote.high[i]
      && p === quote.low[i] && meta.regularMarketPrice !== undefined
      && (p === meta.regularMarketPrice || p === Math.fround(meta.regularMarketPrice))) through = Math.max(through, recentSession.end);
  }
  return {symbol,feed:'yahoo-us-equity-native-5m',completedThrough:through,duplicateDates:[...duplicateDates]};
}

export function yahooVolumeEvidence(result: BarResult | null, symbol: string): VolumeEvidence | null {
  const proof = result?.nativeVolumeReceipt;
  if (!result || result.cacheStatus === 'stale' || result.sourceStale || result.dataState === 'simulated' || result.realtime
    || result.session !== 'regular' || result.archive || !yahooOrigin(result.source)
    || result.yahooRegular5mIdentity?.symbol !== symbol || !proof || proof.symbol !== symbol
    || proof.feed !== 'yahoo-us-equity-native-5m' || result.market?.market !== 'US' || !Number.isFinite(result.asOf)
    || !Number.isSafeInteger(proof.completedThrough) || proof.completedThrough < 0 || proof.completedThrough > result.asOf!
    || !Array.isArray(proof.duplicateDates)) return null;
  const missing = new Set(result.missingVolumeAt);
  return {symbol,market:'US',source:'yahoo-us-rth',asOf:result.asOf!,completedThrough:proof.completedThrough,
    bars:result.bars.map(b => ({time:b.time, volume: b.volumeUnknown || b.volumeSuspect || missing.has(b.time) ? null : b.volume})),
    untrustedDates:[...new Set([...(result.volumeConflictDates ?? []), ...proof.duplicateDates])], closedSessions:result.closedSessions};
}

/** Only prepend older whole source dates; a short or missing current-day response is never
 * replaced by data from the lookback request. Only carry conflicts from dates actually prepended. */
export function prependUsHistory(current: VolumeEvidence, older: VolumeEvidence | null): VolumeEvidence {
  if (!older || older.symbol !== current.symbol || older.source !== 'yahoo-us-rth' || current.source !== older.source
    || !current.bars.length || older.asOf > current.asOf + 86400) return current;
  const first = current.bars.reduce((n,b) => Math.min(n,b.time), Infinity);
  // US RTH always falls on the same UTC calendar day as its local trading day.
  const firstDay = Math.floor(first/86400)*86400;
  const oldBars = older.bars.filter(b => b.time < firstDay && b.time + 300 <= older.completedThrough);
  const contributedDays = new Set(oldBars.map(b => Math.floor(b.time / 86400)));
  const oldConflicts = (older.untrustedDates ?? []).filter(date => contributedDays.has(Date.parse(date + 'T00:00:00Z') / 86_400_000));
  return {...current, bars:[...oldBars, ...current.bars],
    untrustedDates:[...new Set([...(current.untrustedDates ?? []), ...oldConflicts])]};
}

export type TwForecastPacket = { evidence: VolumeEvidence; tradingHalted: boolean };
/** Parse the dedicated entitled volume-only channel. The mixed chart is intentionally not a candidate. */
export function fugleVolumeEvidence(raw: unknown, symbol: string, now: number): TwForecastPacket | null {
  if (!raw || typeof raw !== 'object' || !isTwForecastSymbol(symbol)) return null;
  const v = raw as Record<string, unknown>, asOf = v.asOf, completed = v.completedThrough;
  if (v.version !== 1 || v.source !== 'fugle-tw-regular-lot-5m' || v.unit !== 'shares' || v.symbol !== symbol
    || typeof asOf !== 'number' || !Number.isSafeInteger(asOf) || asOf <= 0 || asOf > now + 5
    || v.date !== sessionDate(now,getMarketProfile(symbol)) || v.date !== sessionDate(asOf,getMarketProfile(symbol))
    || !(completed === null || typeof completed === 'number' && Number.isSafeInteger(completed) && completed > 0 && completed <= asOf)
    || (v.historyUnavailable !== undefined && typeof v.historyUnavailable !== 'boolean')
    || !Array.isArray(v.bars) || v.bars.length > 60*54 || (v.tradingHalted !== undefined && typeof v.tradingHalted !== 'boolean')) return null;
  let prior = 0;
  const bars: {time:number;volume:number}[] = [];
  const today = v.date as string;
  const open = marketDateTime(today,540,getMarketProfile(symbol));
  const quarantined = new Set<string>();
  if (v.untrustedDates !== undefined) {
    if (!Array.isArray(v.untrustedDates) || v.untrustedDates.length > 45) return null;
    const first = new Date((open - 45 * 86400) * 1000).toISOString().slice(0, 10);
    let previous = '';
    for (const day of v.untrustedDates) {
      if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day) || day < first || day >= today || day <= previous
        || !Number.isFinite(Date.parse(day)) || new Date(day).toISOString().slice(0, 10) !== day) return null;
      quarantined.add(day);
      previous = day;
    }
  }
  for (const b of v.bars) {
    if (!b || typeof b !== 'object' || !Number.isSafeInteger(b.time) || b.time <= prior || b.time % 300 !== 0
      || b.time + 300 > asOf || b.time < open - 61*86400 || !Number.isSafeInteger(b.volume) || b.volume < 0
      || (b.time >= open && (completed === null || b.time+300>completed))
      // Regular Taiwan sessions fall on the same UTC date as their Taipei label. A quarantined
      // date must have no rows; reject a contradictory receipt instead of treating them as zero.
      || (quarantined.size > 0 && quarantined.has(new Date(b.time * 1000).toISOString().slice(0,10)))) return null;
    bars.push({time:b.time,volume:b.volume}); prior=b.time;
  }
  return {tradingHalted:v.tradingHalted === true, evidence:{symbol,market:'TW',source:'fugle-regular-lots',asOf,
    completedThrough:completed ?? Math.min(asOf,open-1), bars,
    ...(quarantined.size ? {untrustedDates:[...quarantined]} : {}), ...(v.historyUnavailable ? {historyUnavailable:true} : {})}};
}
