import type { BarResult, MarketDataProvider } from './MarketDataProvider';
import { calendarDate, getMarketProfile, marketDateTime, sessionDate, US_VOLUME_INDICES } from './MarketProfile';
import type { MarketCalendarStore } from './MarketCalendar';
import { yahooOrigin } from './YahooSource';
import type { VolumeEvidence } from './VolumeEstimator';
import { isTurnoverIndex, isTwForecastSymbol } from '../../../supabase/functions/_shared/fugleVolumeEvidence';

export * from '../../../supabase/functions/_shared/fugleVolumeEvidence';

/** The receipt comes from the *native* chart response. Never infer the provider or last closed
 * bucket from a retrieval clock, unrelated realtime quote, adjusted daily volume, or UI label. */
export interface YahooVolumeReceipt {
  symbol: string;
  feed: 'yahoo-us-equity-native-5m';
  completedThrough: number;
  duplicateDates: string[];
}

/** Same limit in breakout_alert/volume_forecast.py. */
const CLOSING_PRINT_SECONDS = 6 * 3600;
const market = getMarketProfile('AAPL');
const ordinaryUs = /^[A-Z][A-Z0-9]{0,6}(?:[.-][A-Z0-9]{1,2})?$/;
/** US stocks, ETFs and the four indices with an intraday volume of their own. */
const usVolumeSymbol = (symbol: string) => ordinaryUs.test(symbol) || US_VOLUME_INDICES.includes(symbol);
export const isForecastSymbol = (symbol: string) => isTwForecastSymbol(symbol) || usVolumeSymbol(symbol);
export const usVolumeInstrument = (symbol: string, type: string | undefined) => US_VOLUME_INDICES.includes(symbol)
  ? type === 'INDEX' : ordinaryUs.test(symbol) && (type === 'EQUITY' || type === 'ETF');

interface NativeDescription {
  symbol?: string; currency?: string; exchangeTimezoneName?: string; dataGranularity?: string; instrumentType?: string;
  regularMarketTime?: number; regularMarketPrice?: number; regularMarketVolume?: number;
  preMarketTime?: number; postMarketTime?: number; atlasIntradayFill?: unknown;
}
/** Same cash-index leg supported by the separate index estimate expansion (#1314); NDX is excluded from correction. */
const dailyVolumeIndices = new Set(US_VOLUME_INDICES.filter(s => s !== '^NDX'));
const dailyInstrument = (symbol:string, type:string|undefined) => dailyVolumeIndices.has(symbol) ? type === 'INDEX'
  : symbol === 'SOXX' ? type === 'ETF' : ordinaryUs.test(symbol) && ['EQUITY','ETF'].includes(type ?? '');

/** Immutable evidence of native USD daily rows, kept separate from archive merges and chart estimates. */
export interface YahooDailyVolumeReceipt {
  symbol: string;
  observedAt: number;
  rows: Readonly<Record<string, { shares: number; rowAt: number; closingPrintAt?: number }>>;
}

export function yahooDailyVolumeReceipt(
  symbol: string, meta: NativeDescription | undefined, times: readonly number[],
  quote: { open: readonly (number|null)[]; high: readonly (number|null)[]; low: readonly (number|null)[];
    close: readonly (number|null)[]; volume?: readonly (number|null)[] },
  bars: BarResult['bars'], observedAt: number,
): YahooDailyVolumeReceipt | undefined {
  if (!dailyInstrument(symbol,meta?.instrumentType) || meta?.symbol !== symbol || meta.currency !== 'USD'
    || meta.exchangeTimezoneName !== market.timezone || meta.dataGranularity !== '1d') return;
  if (!Number.isFinite(observedAt) || observedAt <= 0) return;
  // The existing Edge daily-repair route identifies rows rebuilt from 5m, not true daily volume.
  const filled = meta.atlasIntradayFill;
  if (filled !== undefined && (!Array.isArray(filled) || filled.some(d => typeof d !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(d)))) return;
  const synthetic = new Set<string>(filled as string[]|undefined);
  const dates = new Map<string, number[]>();
  for (const [i, t] of times.entries()) {
    if (!Number.isSafeInteger(t) || t <= 0 || t > observedAt || t < observedAt - 65 * 86400) continue;
    const date = calendarDate(t, market);
    const siblings = dates.get(date) ?? [];
    siblings.push(i); dates.set(date, siblings);
  }
  const normalized = new Map(bars.map(b => [b.time, b]));
  const rows: Record<string, {shares:number; rowAt:number; closingPrintAt?:number}> = {};
  for (const [date, siblings] of dates) {
    if (siblings.length !== 1 || synthetic.has(date)) continue;
    const i = siblings[0]!, t = times[i]!, bar = normalized.get(t);
    const shares = quote.volume?.[i], close = quote.close[i];
    // Reject repaired, missing or contradictory raw OHLC/volume. Match the native 1D row.
    if (!bar || !Number.isSafeInteger(shares) || shares! <= 0 || bar.volume !== shares
      || close !== bar.close || quote.open[i] !== bar.open || quote.high[i] !== bar.high || quote.low[i] !== bar.low
      || bar.volumeUnknown || bar.volumeSuspect) continue;
    const print = meta.regularMarketTime;
    const closingPrintAt = print !== undefined && print <= observedAt && print !== meta.preMarketTime && print !== meta.postMarketTime &&
      shares === meta.regularMarketVolume &&
      sessionDate(print, market) === date && meta.regularMarketPrice !== undefined
      && (bar.close === meta.regularMarketPrice || bar.close === Math.fround(meta.regularMarketPrice))
      ? print : undefined;
    rows[date] = { shares:shares!, rowAt:t, ...(closingPrintAt !== undefined ? {closingPrintAt} : {}) };
  }
  return { symbol, observedAt, rows };
}

/** A daily snapshot made during its own session can never become final through the passage of time. */
export function verifiedUsDailyTotals(receipt: YahooDailyVolumeReceipt | undefined | null, symbol: string,
  now: number, calendar: Pick<MarketCalendarStore, 'sessionForDate'>): Readonly<Record<string, number>> {
  if (!receipt || receipt.symbol !== symbol || symbol === '^NDX' || receipt.observedAt > now) return {};
  const retrievalDate = sessionDate(receipt.observedAt, market);
  return Object.fromEntries(Object.entries(receipt.rows).flatMap(([date, row]) => {
    const s = calendar.sessionForDate('US', date);
    if (!s || s.close > receipt.observedAt || !Number.isSafeInteger(row.shares) || row.shares <= 0
      || (row.rowAt !== s.open && row.rowAt !== Date.parse(date + 'T00:00:00Z') / 1000)) return [];
    if (date >= retrievalDate && !(row.closingPrintAt !== undefined && row.closingPrintAt >= s.close
      && row.closingPrintAt <= Math.min(receipt.observedAt, s.close + (dailyVolumeIndices.has(symbol) ? 6*3600 : 900)))) return [];
    return [[date, row.shares]];
  }));
}

/** The SOX proxy must supply BOTH daily and native 5-minute evidence; never mix index and ETF volume. */
export function usVolumeAnchorSymbol(symbol: string): string | null {
  if (symbol === '^NDX') return null;
  return symbol === '^SOX' ? 'SOXX' : ordinaryUs.test(symbol) || dailyVolumeIndices.has(symbol) ? symbol : null;
}

export function withUsDailyVolume(evidence: VolumeEvidence, displaySymbol: string,
  receipts: readonly (YahooDailyVolumeReceipt | undefined)[], now: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'>): VolumeEvidence {
  const sourceSymbol = usVolumeAnchorSymbol(displaySymbol);
  if (!sourceSymbol || evidence.market !== 'US' || evidence.source !== 'yahoo-us-rth'
    || evidence.symbol !== sourceSymbol) return evidence;
  const ordered = receipts.filter((r): r is YahooDailyVolumeReceipt => !!r)
    .sort((a,b) => a.observedAt - b.observedAt);
  const dailyTotals = Object.assign({}, ...ordered.map(r => verifiedUsDailyTotals(r,sourceSymbol,now,calendar))) as Record<string,number>;
  return Object.keys(dailyTotals).length ? {...evidence,dailyTotals} : evidence;
}

const dailyReads = new WeakMap<MarketDataProvider, Map<string,{
  day:string; context:string; result:Promise<YahooDailyVolumeReceipt | undefined>;
}>>();
/** One additional request (including a failure) per provider/symbol/trading day, even after
 * remounts, concurrent consumers or access changes. Results are never lent between accounts.
 * The normal daily feed can still add a newly verified closing row without spending a request. */
export function readUsDailyVolumeOnce(provider: MarketDataProvider, symbol: string, day: string, context: string,
  reserve: (symbol:string,day:string,context:string)=>Promise<boolean>, isCurrent:()=>boolean) {
  if (!provider.getUsDailyVolume || usVolumeAnchorSymbol(symbol) !== symbol) return Promise.resolve(undefined);
  const entries = dailyReads.get(provider) ?? new Map<string,{day:string; context:string; result:Promise<YahooDailyVolumeReceipt | undefined>}>();
  dailyReads.set(provider,entries);
  const old = entries.get(symbol);
  if (old?.day === day) return old.context === context ? old.result : Promise.resolve(undefined);
  if (old && old.day > day) return Promise.resolve(undefined);
  for (const [key, entry] of entries) if (entry.day < day) entries.delete(key);
  const result = Promise.resolve().then(()=>reserve(symbol,day,context)).then(allowed =>
    allowed && isCurrent() ? provider.getUsDailyVolume!(symbol,new AbortController().signal) : undefined).catch(()=>undefined);
  entries.set(symbol,{day,context,result});
  return result;
}

export function yahooVolumeReceipt(
  symbol: string, meta: NativeDescription | undefined, times: readonly number[],
  quote: { open: readonly (number|null)[]; high: readonly (number|null)[]; low: readonly (number|null)[];
    close: readonly (number|null)[]; volume?: readonly (number|null)[] },
  bars: BarResult['bars'], asOf: number, recentSession?: BarResult['yahooVolumeSession'], matched?: BarResult['yahooVolumeReconciled'],
): YahooVolumeReceipt | undefined {
  if (!usVolumeInstrument(symbol, meta?.instrumentType) || meta?.symbol !== symbol || meta.currency !== 'USD'
    || meta.exchangeTimezoneName !== market.timezone || meta.dataGranularity !== '5m') return;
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
  // The official close is printed seconds to minutes after the bell (most stocks) or later (indices).
  const settledAt = meta.regularMarketTime;
  if (recentSession && asOf >= recentSession.end && settledAt !== undefined
    && settledAt >= recentSession.end && settledAt < recentSession.end + CLOSING_PRINT_SECONDS) {
    const i = times.indexOf(recentSession.end), p = quote.close[i];
    if (i >= 0 && i === times.lastIndexOf(recentSession.end) && p != null && p > 0 && quote.volume?.[i] === 0 && p === quote.open[i] && p === quote.high[i]
      && p === quote.low[i] && meta.regularMarketPrice !== undefined
      && (p === meta.regularMarketPrice || p === Math.fround(meta.regularMarketPrice))) through = Math.max(through, recentSession.end);
  }
  return {symbol,feed:'yahoo-us-equity-native-5m',completedThrough:through,duplicateDates:[...duplicateDates]};
}

export function yahooVolumeEvidence(result: BarResult | null, symbol: string): VolumeEvidence | null {
  const proof = result?.nativeVolumeReceipt;
  if (isTurnoverIndex(symbol) || !result || result.cacheStatus === 'stale' || result.sourceStale || result.dataState === 'simulated' || result.realtime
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
  if (!older || older.metric || current.metric || older.symbol !== current.symbol || older.source !== 'yahoo-us-rth' || current.source !== older.source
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
