import { twRealtimeLabel } from './twRealtimeStatus';
import { getMarketProfile, marketDateTime, sessionDate, type MarketProfile } from './MarketProfile';
import { intervalSeconds, type Timeframe } from './Timeframes';
import type { Bar, BarResult } from './MarketDataProvider';
import type { CalendarSession } from './MarketCalendar';

const nativeIntervals = ['5m', '15m', '30m', '1H'] as const;
export function isTaiwanNativeInterval(market: MarketProfile, tf?: string): tf is typeof nativeIntervals[number] {
  return market.market === 'TW' && nativeIntervals.some(value => value === tf);
}

/** Taiwan's regular session opens at 09:00 UTC+8. A last quote stamped between slots is not an OHLCV interval. */
export function isTaiwanIntervalStamp(time: number, tf: typeof nativeIntervals[number], market: MarketProfile): boolean {
  const openOffset = (market.sessionOpenMinutes - 480) * 60;
  const fromOpen = ((time - openOffset) % 86400 + 86400) % 86400;
  const length = (market.sessionCloseMinutes - market.sessionOpenMinutes) * 60;
  // The provider has a distinct instantaneous close observation at exactly 13:30.
  return fromOpen === length || (fromOpen < length && fromOpen % intervalSeconds[tf] === 0);
}

const timeFormat = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const hhmm = (t: number) => timeFormat.format(t * 1000);
type Sample = Pick<BarResult, 'bars' | 'asOf' | 'sessionCloseObservations' | 'dataState' | 'realtime'>;

/** A witnessed native Fugle auction is a distinct closing trade, not a normal five-minute window or a Yahoo placeholder. */
export function isVerifiedTaiwanAuction(bar: Bar, result: Pick<Sample, 'asOf' | 'realtime'>, tf: Timeframe,
  profile: MarketProfile, session?: CalendarSession | null): boolean {
  if (tf !== '5m' || profile.market !== 'TW' || session === null || result.realtime?.kind !== 'fugle' ||
      result.realtime.formingAt === bar.time || !result.realtime.observedAt || result.realtime.observedAt < bar.time ||
      result.asOf === undefined || result.asOf < result.realtime.observedAt || !Number.isSafeInteger(bar.volume) || bar.volume <= 0 ||
      bar.close <= 0 || bar.open !== bar.close || bar.low !== bar.close || bar.high !== bar.close) return false;
  const date = sessionDate(bar.time, profile);
  if (sessionDate(result.realtime.observedAt, profile) !== date || !session && [0,6].includes(new Date(date).getUTCDay())) return false;
  return bar.time === (session?.close ?? marketDateTime(date, profile.sessionCloseMinutes, profile));
}

/** Describe only the returned data, never synthesis or a promise that the last interval is final. */
export function taiwanCandleCoverage(result: Sample, tf: Timeframe, profile: MarketProfile, now: number, session?: CalendarSession | null): string | null {
  if (!isTaiwanNativeInterval(profile, tf) || result.dataState === 'simulated') return null;
  const last = result.bars.at(-1)?.time;
  if (!last) return null;
  const date = sessionDate(last, profile);
  const today = sessionDate(now, profile) === date;
  const close = today && session ? session.close : marketDateTime(date, profile.sessionCloseMinutes, profile);
  // Delay and the live source only matter for today's bars; a finished day is complete either way.
  const label = !result.realtime ? '' : (result.realtime.kind === 'yahoo' && !today ? 'Yahoo' : twRealtimeLabel(result.realtime)) + ' · ';
  const prefix = date.slice(5).replace('-', '/') + ' ';
  if (last === close) return label + (isVerifiedTaiwanAuction(result.bars.at(-1)!, result, tf, profile, today ? session : undefined)
    ? '收盤集合競價 ' : result.sessionCloseObservations?.includes(last) ? '收盤觀測點 ' : '來源收盤時點 ') + prefix + hhmm(last) + ' 台北';
  if (!isTaiwanIntervalStamp(last, tf, profile) || last > close) return label + '來源時點 ' + prefix + hhmm(last) + ' 台北（非標準分 K）';
  const end = Math.min(last + intervalSeconds[tf], close);
  let text = label + '最後 K 棒 ' + (result.realtime?.kind === 'fugle' && today ? '' : prefix) + hhmm(last) + '–' + hhmm(end) + ' 台北';
  if (today && session !== null) {
    const lag = Math.floor((Math.min(now, close) - end) / 60);
    if (lag > 0) text += now >= close ? ' · 距收盤 ' + lag + ' 分鐘' : ' · 距現在 ' + lag + ' 分鐘';
    else if (now >= last && now < end) text += ' · 區間尚未結束';
  }
  if (result.realtime?.kind === 'fugle' && result.realtime.formingAt === last) text += ' · 尚未定稿';
  return text;
}

/** One extra opportunity after Yahoo's observed ~20min delay. No polling extension, catch-up loop or synthetic final bar. */
export function taiwanClosingReadKey(result: Sample, tf: Timeframe, symbol: string, now: number, session?: CalendarSession | null): string | null {
  const market = getMarketProfile(symbol);
  if (!isTaiwanNativeInterval(market, tf) || session === null || (result.dataState !== 'delayed' && result.realtime?.kind !== 'fugle')) return null;
  const last = result.bars.at(-1)?.time;
  const day = sessionDate(now, market);
  if (!last || sessionDate(last, market) !== day || (!session && [0,6].includes(new Date(day).getUTCDay()))) return null;
  const close = session?.close ?? marketDateTime(day, market.sessionCloseMinutes, market);
  // A foreground chart may already have refreshed manually after the lag window.
  if (now < close + 21 * 60 || now >= close + 30 * 60 || last >= close || (result.asOf ?? 0) >= close + 21 * 60) return null;
  return symbol + ':' + tf + ':' + day;
}
