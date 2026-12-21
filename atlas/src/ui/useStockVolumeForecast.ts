import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { VolumeAccessUnavailable } from '../market-data/EdgeYahooProvider';
import { marketCalendar } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import type { BarResult, MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import { watchIntradayRefresh } from '../market-data/intradayRefresh';
import { forecastVolume, HistoricalVolumeProfileCache, type VolumeEvidence } from '../market-data/VolumeEstimator';
import { isTwForecastSymbol, prependUsHistory, yahooVolumeEvidence, type TwForecastPacket } from '../market-data/volumeForecastFeed';

const watchVisibility = (listener: () => void) => {
  document.addEventListener('visibilitychange', listener); return () => document.removeEventListener('visibilitychange', listener);
};
const visible = () => !document.hidden;
/** Scope external flags to the right market/symbol and observation. Never infer a halt from a stale/flat candle. */
export function verifiedStockPause(symbol: string, q: Quote | null | undefined, now: number) {
  const p = q?.tradingPause;
  return q?.symbol === symbol && !!p && p.reason === (isTwForecastSymbol(symbol) ? 'TW_LIMIT_LOCKED' : 'US_LULD_HALTED')
    && Number.isSafeInteger(p.observedAt) && p.observedAt <= now && now - p.observedAt <= 120
    && sessionDate(now,getMarketProfile(symbol)) === sessionDate(p.observedAt,getMarketProfile(symbol));
}

/** One consumer shared by the chart chip and the volume tab. US snapshots reuse the chart provider;
 * only an insufficient primary window gets one longer historical read per active symbol/session.
 * TW never uses the display chart (it can splice Yahoo history + a private Fugle current day).
 * The private profile is in RAM, cleared on background/logout/account, symbol and market-date changes. */
export function useStockVolumeForecast(symbol: string, provider: MarketDataProvider, bars: BarResult|null,
  enabled: boolean, ready: boolean, quote?: Quote|null) {
  const visibility = useSyncExternalStore(watchVisibility,visible,()=>false);
  const context = useSyncExternalStore(accessState.subscribe,getStorageContextKey,getStorageContextKey);
  const active = enabled && visibility;
  const tw = isTwForecastSymbol(symbol);
  const [clock,setClock] = useState<{at:number; key:string}>();
  const [packet,setPacket] = useState<{key:string; value:TwForecastPacket|null; reason?:string}>();
  const [extra,setExtra] = useState<{key:string; value:VolumeEvidence|null}>();
  const baseKey = [provider.id,context,symbol,ready,active].join('|');
  const day = sessionDate(Date.now()/1000,getMarketProfile(symbol));
  const key = baseKey + '|' + day;
  const historyCache = useMemo(()=>new HistoricalVolumeProfileCache(),[key]);

  useEffect(()=>{
    if (!active) { setPacket(undefined); setExtra(undefined); return; }
    const abort = new AbortController();
    let attempted = false, finalRead = false, finalVerified = false, finalRetry = false;
    let lastGrantCheck = -Infinity, retryGrantAt = 0;
    const GRANT_INTERVAL = 15 * 60;
    const stop = watchIntradayRefresh({lastAttempt:-Infinity},60_000,async()=>{
      const at = Math.floor(Date.now()/1000);
      await marketCalendar.ensure(at*1000);
      if (abort.signal.aborted || document.hidden) return;
      setClock({at,key});
      if (!tw || !ready || !provider.getTwVolumeEvidence || at < retryGrantAt) return;
      const s = marketCalendar.sessionForDate('TW',day);
      // Known holidays never poll. With no calendar we cannot confirm a trading day.
      if (!s || sessionDate(at,getMarketProfile(symbol)) !== day) return;
      // An entitlement may be granted or revoked while this same tab/account remains open.
      // Rechecking finished results costs no vendor requests. A denial backs off for 15 minutes.
      if (retryGrantAt) { attempted = false; finalRead = false; finalRetry = false; retryGrantAt = 0; }
      let readQuote = !attempted || at >= s.open && at < s.close;
      if (at >= s.close) {
        if (!finalRead && (!attempted || at >= s.close + 60)) { readQuote = true; finalRead = true; }
        else if (finalRead && !finalVerified && !finalRetry && at >= s.close + 21 * 60 && at < s.close + 23 * 60) {
          readQuote = true; finalRetry = true;
        }
      }
      if (!readQuote && (at - lastGrantCheck < GRANT_INTERVAL || !provider.verifyTwVolumeAccess)) return;
      lastGrantCheck = at;
      try {
        if (!readQuote) { await provider.verifyTwVolumeAccess!(symbol, abort.signal); return; }
        attempted = true;
        const value = await provider.getTwVolumeEvidence(symbol, abort.signal);
        finalVerified = value.evidence.completedThrough >= s.close;
        if (!abort.signal.aborted && !document.hidden) setPacket({ key, value });
      } catch (err) {
        const denied = err instanceof VolumeAccessUnavailable;
        if (denied || !readQuote) retryGrantAt = at + GRANT_INTERVAL;
        if (!abort.signal.aborted) setPacket({ key, value:null,
          reason:denied ? (err as Error).message : '無法驗證富果整股分時資料，不以 Yahoo 或日 K 代算。' });
      }
    });
    return ()=>{stop();abort.abort();};
  },[key,active,day,provider,ready,symbol,tw]);

  const us = useMemo(()=>!tw && active && ready ? yahooVolumeEvidence(bars,symbol) : null,[tw,active,ready,bars,symbol]);
  const twPacket = packet?.key===key ? packet.value : null;
  const extended = extra?.key===key ? extra.value : null;
  const evidence = useMemo(()=>tw ? twPacket?.evidence ?? null : us ? prependUsHistory(us,extended) : null,[tw,twPacket,us,extended]);
  const canScore = active && clock?.key===key;
  const now = Math.min(Math.floor(Date.now()/1000),Math.max(clock?.at ?? 0,evidence?.asOf ?? 0));
  const computed = useMemo(()=>!canScore ? null : forecastVolume({symbol,day,now,evidence,calendar:marketCalendar,profileCache:historyCache,
    haltedOrLocked: twPacket?.tradingHalted || verifiedStockPause(symbol,quote,now),
    unavailableReason: !ready ? '目前無法取得已授權的 5 分 K。' : !tw ? undefined :
      packet?.key===key ? packet.reason : undefined,
  }),[canScore,symbol,day,now,evidence,historyCache,twPacket,quote,ready,tw,packet,key]);
  const needsHistory = !!(canScore && !tw && ready && us && computed && computed.validHistoryDays<20
    && computed.status!=='special_day_skipped' && marketCalendar.sessionForDate('US',day) && provider.getUsVolumeHistory);
  const attemptedKey = useRef('');
  useEffect(()=>{
    if (!active) { attemptedKey.current=''; return; }
    if (!needsHistory || attemptedKey.current===key) return;
    const abort = new AbortController();
    attemptedKey.current=key;
    void provider.getUsVolumeHistory!(symbol,abort.signal).then(value=>{
      if (!abort.signal.aborted) setExtra({key,value});
    },()=>{ if (!abort.signal.aborted) setExtra({key,value:null}); });
    return ()=>{ abort.abort(); };
  },[active,key,needsHistory,provider,symbol]);
  return computed;
}
