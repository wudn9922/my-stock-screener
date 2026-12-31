import { TAIWAN_INDEX_EXCHANGES, getMarketProfile, marketDateTime, sessionDate } from './marketProfile.ts';
import type { VolumeEvidence } from './volumeEstimator.ts';

export const isTurnoverIndex = (symbol: string) => Object.hasOwn(TAIWAN_INDEX_EXCHANGES,symbol);
export const isTwForecastSymbol = (symbol: string) => /^[1-9]\d{3}\.TWO?$/.test(symbol);

export type TwForecastPacket = { evidence: VolumeEvidence; tradingHalted: boolean };
/** Parse the dedicated entitled volume-only channel. The mixed chart is intentionally not a candidate. */
export function fugleVolumeEvidence(raw: unknown, symbol: string, now: number): TwForecastPacket | null {
  const index = isTurnoverIndex(symbol);
  if (!raw || typeof raw !== 'object' || !(index || isTwForecastSymbol(symbol))) return null;
  const v = raw as Record<string, unknown>, asOf = v.asOf, completed = v.completedThrough;
  if (index ? v.source !== 'fugle-index-5m' || v.metric !== 'turnover' || v.unit !== 'TWD'
    : v.source !== 'fugle-tw-regular-lot-5m' || v.unit !== 'shares' || v.metric !== undefined) return null;
  if (v.version !== 1 || v.symbol !== symbol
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
    if (!b || typeof b !== 'object' || (index ? 'volume' in b : 'turnover' in b)) return null;
    const value = index ? b.turnover : b.volume;
    if (!Number.isSafeInteger(b.time) || b.time <= prior || b.time % 300 !== 0
      || b.time + 300 > asOf || b.time < open - 61*86400 || !Number.isSafeInteger(value) || value < 0
      || (b.time >= open && (completed === null || b.time+300>completed))
      // Regular Taiwan sessions fall on the same UTC date as their Taipei label. A quarantined
      // date must have no rows; reject a contradictory receipt instead of treating them as zero.
      || (quarantined.size > 0 && quarantined.has(new Date(b.time * 1000).toISOString().slice(0,10)))) return null;
    if (index && ((b.time % 86400) < 3600 || (b.time % 86400) >= 19800 ||
        b.time < open-45*86400 || b.time >= open && b.time !== (prior < open ? open : prior+300))) return null;
    bars.push({time:b.time,volume:value}); prior=b.time;
  }
  if (index) {
    if (completed !== (prior < open ? null : prior+300) || v.tradingHalted !== undefined || v.historyUnavailable !== undefined) return null;
    return {tradingHalted:false, evidence:{symbol,market:'TW',source:'fugle-index-turnover',metric:'turnover',unit:'TWD',
      asOf,completedThrough:completed ?? open-1,bars}};
  }
  return {tradingHalted:v.tradingHalted === true, evidence:{symbol,market:'TW',source:'fugle-regular-lots',asOf,
    completedThrough:completed ?? Math.min(asOf,open-1), bars,
    ...(quarantined.size ? {untrustedDates:[...quarantined]} : {}), ...(v.historyUnavailable ? {historyUnavailable:true} : {})}};
}
