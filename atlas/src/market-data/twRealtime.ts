import { unknownRealtimeReason, twRealtimeLabel, type RealtimeStatus } from './twRealtimeStatus';
import type { BarResult, MarketDataProvider, Timeframe } from './MarketDataProvider';
import { getMarketProfile, sessionDate } from './MarketProfile';
import { isTaiwanIntervalStamp, isTaiwanNativeInterval } from './taiwanIntradayClock';

/** Ordinary TW shares and 00-prefixed ETFs only; never indices, warrants or ETNs. */
export function supportsTwRealtime(symbol: string, timeframe: string) {
  return /^(?:[1-9]\d{3}|00\d{2,4}[A-Z]?)\.TWO?$/.test(symbol)
    && isTaiwanNativeInterval(getMarketProfile(symbol), timeframe);
}


export function supportsTwIndexRealtime(symbol:string, timeframe:string) {
  return (symbol === '^TWII' || symbol === '^TWOII') && isTaiwanNativeInterval(getMarketProfile(symbol),timeframe);
}

export function realtimeMeta(raw: unknown): Record<string, unknown> | undefined {
  return (raw as { chart?: { result?: { meta?: Record<string, unknown> }[] } })?.chart?.result?.[0]?.meta;
}

/** Only an opted-in Edge read may use this label. Older Edge ignores the request flag and stays Yahoo. */
export function annotateRealtime(result: BarResult, raw: unknown, symbol: string, timeframe: Timeframe): BarResult {
  const meta = realtimeMeta(raw);
  const code = meta?.atlasRealtime;
  let state: RealtimeStatus;
  if (code === 'fugle-history') {
    const market = getMarketProfile(symbol), last = result.bars.at(-1)?.time;
    if (symbol !== '^TWOII' || !last || !result.asOf || !isTaiwanNativeInterval(market,timeframe) ||
        !isTaiwanIntervalStamp(last,timeframe,market) || meta?.atlasLastTradingDate !== sessionDate(last,market) ||
        sessionDate(last,market) >= sessionDate(result.asOf,market) || result.bars.some(b=>!b.volumeUnknown))
      throw new Error('指數歷史分 K 未通過驗證');
    state = {kind:'fugle-history',date:sessionDate(last,market)};
    const source = twRealtimeLabel(state);
    const asOf = Date.parse(state.date+'T13:30:00+08:00')/1000;
    return {...result,asOf,source,realtime:state,dataState:'delayed',delayed:true,
      quote:result.quote && {...result.quote,asOf,source,dataState:'delayed'}};
  }
  if (code === 'fugle') {
    const market = getMarketProfile(symbol), last = result.bars.at(-1)?.time, forming = meta?.atlasRealtimeFormingAt;
    if (!last || !result.asOf || !isTaiwanNativeInterval(market, timeframe) || !isTaiwanIntervalStamp(last, timeframe, market)
      || sessionDate(last, market) !== sessionDate(result.asOf, market) || !(forming === null || forming === last))
      throw new Error('即時行情的最後一根 K 棒未通過時段驗證');
    // Old/partial Edge metadata cannot prove agreement. Volume comparability is a separate contract.
    const check = meta?.atlasRealtimeCheck;
    const crossVerified = meta?.atlasRealtimeVerified === true && check != null && typeof check === 'object'
      && (!('verified' in check) || check.verified === true)
      && 'overlapBars' in check && typeof check.overlapBars === 'number' && Number.isSafeInteger(check.overlapBars) && check.overlapBars > 0;
    const observedAt = meta?.atlasRealtimeObservedAt;
    state = { ...(typeof observedAt === 'number' && Number.isSafeInteger(observedAt) && observedAt >= last
        && observedAt <= result.asOf ? { observedAt } : {}),
      kind: 'fugle', formingAt: forming, crossVerified,
      comparableShares: meta?.atlasRealtimeVolumeUnit === 'shares' && meta?.atlasRealtimeVolumeComparable === true };
  } else {
    state = { kind: 'yahoo', reason: unknownRealtimeReason(code) };
  }
  // Keep the normalizer's conflict notes (e.g. #651) after the specific market-data provenance.
  const suffix = result.source.indexOf(' · ');
  return { ...result, realtime: state, source: twRealtimeLabel(state) + (suffix < 0 ? '' : result.source.slice(suffix)),
    dataState: state.kind === 'fugle' ? 'live' : 'delayed', delayed: state.kind !== 'fugle' };
}

/** A capability of the open chart, not of background quote readers, alerts or screeners. */
export function readWorkspaceBars(provider: MarketDataProvider, symbol: string, tf: Timeframe,
  signal: AbortSignal, visibleChart: boolean, refresh = false): Promise<BarResult> {
  if (visibleChart && (supportsTwRealtime(symbol, tf) || supportsTwIndexRealtime(symbol, tf)) && provider.getTwChartBars)
    return provider.getTwChartBars(symbol, tf, signal);
  return refresh && provider.refreshBars ? provider.refreshBars(symbol, tf, signal) : provider.getBars(symbol, tf, undefined, signal);
}
