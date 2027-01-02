import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { canPersist, getStorageContextKey } from '../auth/storage';
import { VolumeAccessUnavailable } from '../market-data/EdgeYahooProvider';
import { MarketSpecialDayCalendar } from '../market-data/MarketSpecialDayCalendar';
import { marketCalendar } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import type { BarResult, MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import { watchIntradayRefresh } from '../market-data/intradayRefresh';
import { reserveUsDailyVolumeAttempt } from '../market-data/usDailyVolumeAttempt';
import { forecastVolume, HistoricalVolumeProfileCache, type VolumeEvidence } from '../market-data/VolumeEstimator';
import { isTurnoverIndex, isTwForecastSymbol, prependUsHistory, readUsDailyVolumeOnce, usVolumeAnchorSymbol, withUsDailyVolume, yahooVolumeEvidence,
  type YahooDailyVolumeReceipt, type TwForecastPacket } from '../market-data/volumeForecastFeed';

const watchVisibility = (listener: () => void) => {
  document.addEventListener('visibilitychange', listener); return () => document.removeEventListener('visibilitychange', listener);
};
const visible = () => !document.hidden;
const GRANT_INTERVAL_MS = 15 * 60_000;
// This grant covers the account, not a ticker or a panel. Retain only negative cooldowns in
// document memory across route/symbol/hide changes, never persist credentials or positive grants.
const twDeniedUntil = new WeakMap<MarketDataProvider, Map<string, number>>();
const deniedUntil = (provider: MarketDataProvider, account: string | null) =>
  account ? twDeniedUntil.get(provider)?.get(account) ?? 0 : 0;
function coolDownDeniedAccount(provider: MarketDataProvider, account: string, now: number) {
  const entries = twDeniedUntil.get(provider) ?? new Map<string, number>();
  for (const [key, until] of entries) if (until <= now) entries.delete(key);
  entries.set(account, now + GRANT_INTERVAL_MS);
  twDeniedUntil.set(provider, entries);
}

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
  enabled: boolean, ready: boolean, quote?: Quote|null, dailyChart?: YahooDailyVolumeReceipt, dailyLive?: YahooDailyVolumeReceipt) {
  const visibility = useSyncExternalStore(watchVisibility,visible,()=>false);
  const { userId: account, settled, revision, error } = useSyncExternalStore(accessState.subscribe,accessState.getSnapshot,accessState.getSnapshot);
  const context = getStorageContextKey();
  const active = enabled && visibility;
  const index = isTurnoverIndex(symbol);
  const tw = index || isTwForecastSymbol(symbol);
  // AccessController publishes an unverified transitional epoch before the new account settles.
  // Do not send an abort-and-repeat grant request in that window. A settled storage-service
  // failure, on the other hand, does not revoke the separately verified market credential.
  const twReady = ready && !!account && settled && (revision !== 'unverified' || error !== null);
  const [clock,setClock] = useState<{at:number; key:string}>();
  const [packet,setPacket] = useState<{key:string; value:TwForecastPacket|null; reason?:string}>();
  const [extra,setExtra] = useState<{key:string; value:VolumeEvidence|null}>();
  const [dailyExtra,setDailyExtra] = useState<{key:string; value:YahooDailyVolumeReceipt|undefined}>();
  const baseKey = [provider.id,context,symbol,tw ? twReady : ready,active].join('|');
  const day = sessionDate(Date.now()/1000,getMarketProfile(symbol));
  const key = baseKey + '|' + day + (index ? '|' + account + '|' + revision + '|turnover|TWD' : '');
  const historyCache = useMemo(()=>new HistoricalVolumeProfileCache(),[key]);

  useEffect(()=>{
    if (!active) { setPacket(undefined); setExtra(undefined); return; }
    const abort = new AbortController();
    const stopGrant = index && provider.onTwIndexDenied?.(() => {
      setPacket({key, value:null});
    });
    let attempted = false, finalRead = false, finalVerified = false, finalRetry = false;
    let lastGrantCheck = -Infinity, retryGrantAt = 0, grantWasDenied = false;
    const stop = watchIntradayRefresh({lastAttempt:-Infinity},60_000,async()=>{
      const at = Math.floor(Date.now()/1000);
      await marketCalendar.ensure(at*1000);
      if (abort.signal.aborted || document.hidden || getStorageContextKey() !== context) return;
      setClock({at,key});
      if (!tw || !twReady || !provider.getTwVolumeEvidence || at < retryGrantAt) return;
      if (!index && Date.now() < deniedUntil(provider, account)) { grantWasDenied = true; return; }
      const s = marketCalendar.sessionForDate('TW',day);
      // Known holidays never poll. With no calendar we cannot confirm a trading day.
      if (!s || sessionDate(at,getMarketProfile(symbol)) !== day) return;
      // An entitlement may be granted or revoked while this same tab/account remains open.
      // Rechecking finished results costs no vendor requests. A denial backs off for 15 minutes.
      if (grantWasDenied || retryGrantAt) {
        attempted = false; finalRead = false; finalRetry = false; retryGrantAt = 0; grantWasDenied = false;
      }
      let readQuote = !attempted || at >= s.open && at < s.close;
      if (at >= s.close) {
        if (!finalRead && (!attempted || at >= s.close + 60)) { readQuote = true; finalRead = true; }
        else if (finalRead && !finalVerified && !finalRetry && at >= s.close + 21 * 60 && at < s.close + 23 * 60) {
          readQuote = true; finalRetry = true;
        }
      }
      if (!readQuote && ((at - lastGrantCheck) * 1000 < GRANT_INTERVAL_MS || !provider.verifyTwVolumeAccess)) return;
      lastGrantCheck = at;
      try {
        if (!readQuote) { await provider.verifyTwVolumeAccess!(symbol, abort.signal); return; }
        attempted = true;
        const value = await provider.getTwVolumeEvidence(symbol, abort.signal);
        finalVerified = value.evidence.completedThrough >= s.close;
        if (!abort.signal.aborted && !document.hidden && getStorageContextKey() === context) setPacket({ key, value });
      } catch (err) {
        if (abort.signal.aborted || getStorageContextKey() !== context) return;
        const denied = err instanceof VolumeAccessUnavailable && err.confirmed;
        if (denied && account) {
          if (!index) coolDownDeniedAccount(provider, account, Date.now());
          grantWasDenied = true;
        } else if (!readQuote) {
          retryGrantAt = Math.ceil((Date.now() + GRANT_INTERVAL_MS) / 1000);
        }
        setPacket({ key, value:null, reason: denied ? err.message : index ? '無法驗證富果指數成交金額。' : '無法驗證富果整股分時資料，不以 Yahoo 或日 K 代算。' });
      }
    });
    return ()=>{if (stopGrant) stopGrant(); stop();abort.abort();};
  },[key,active,account,context,day,index,provider,symbol,tw,twReady]);

  const us = useMemo(()=>!tw && active && ready ? yahooVolumeEvidence(bars,symbol) : null,[tw,active,ready,bars,symbol]);
  const twPacket = packet?.key===key && (!index || twReady) ? packet.value : null;
  const extended = extra?.key===key ? extra.value : null;
  const nativeEvidence = useMemo(()=>tw ? twPacket?.evidence ?? null : us ? prependUsHistory(us,extended) : null,[tw,twPacket,us,extended]);
  const additionalDaily = dailyExtra?.key === key ? dailyExtra.value : undefined;
  const canScore = active && clock?.key===key;
  // Yahoo receipts retain milliseconds. Truncating the US wall clock makes a daily
  // receipt observed in this same second look as if it came from the future until the next tick.
  const wall = Date.now()/1000;
  const now = Math.min(tw ? Math.floor(wall) : wall,Math.max(clock?.at ?? 0,nativeEvidence?.asOf ?? 0,
    !tw ? Math.max(dailyChart?.observedAt ?? 0,dailyLive?.observedAt ?? 0,additionalDaily?.observedAt ?? 0) : 0));
  const evidence = useMemo(()=>!tw && nativeEvidence ? withUsDailyVolume(nativeEvidence,symbol,
    [dailyChart,dailyLive,additionalDaily],now,marketCalendar) : nativeEvidence,
  [tw,nativeEvidence,symbol,dailyChart,dailyLive,additionalDaily,now]);
  const computed = useMemo(()=>!canScore ? null : forecastVolume({symbol,day,now,evidence,calendar:marketCalendar,profileCache:historyCache,
    haltedOrLocked: !index && (twPacket?.tradingHalted || verifiedStockPause(symbol,quote,now)),
    unavailableReason: !ready ? '目前無法取得已授權的 5 分 K。' : !tw ? undefined :
      packet?.key===key ? packet.reason : undefined,
  }),[canScore,symbol,day,now,index,evidence,historyCache,twPacket,quote,ready,tw,packet,key]);
  // Only ask for extra daily coverage if the already-loaded chart/live daily rows are insufficient.
  // Never repeat on the minute tick, even when the response was unable to fill every date.
  const needsDaily = !!(canScore && !tw && ready && settled && canPersist() && usVolumeAnchorSymbol(symbol) === symbol && nativeEvidence && marketCalendar.sessionForDate('US',day) &&
    provider.getUsDailyVolume && computed && computed.refDate && computed.validHistoryDays >= 15 && (() => {
      const rules = new MarketSpecialDayCalendar(marketCalendar);
      // Use the same special-day exclusions. Include a surplus of previous sessions if
      // the 5m history had holes; the core still selects the exact twenty eligible days.
      const dates = marketCalendar.recentSessions('US',day,40,new Set(nativeEvidence.closedSessions))
        .filter(d => d < day && rules.classify('US',d,now).kind === 'normal').slice(-20);
      return rules.classify('US',day,now).kind === 'normal' &&
        (evidence?.dailyTotals?.[computed.refDate!] === undefined || dates.some(d => evidence?.dailyTotals?.[d] === undefined));
    })());
  useEffect(()=>{
    if (!needsDaily) return;
    let live = true;
    void readUsDailyVolumeOnce(provider,symbol,day,context,reserveUsDailyVolumeAttempt,
      ()=> !document.hidden && getStorageContextKey() === context).then(value=>{
      if (live && !document.hidden && getStorageContextKey() === context) setDailyExtra({key,value});
    });
    return ()=>{live=false;};
  },[needsDaily,provider,symbol,day,context,key]);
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
  return { forecast: computed, legacyTwRatio: active && !index && tw && twReady && Date.now() < deniedUntil(provider, account) };
}
