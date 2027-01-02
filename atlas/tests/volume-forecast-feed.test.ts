import { describe, expect, it, vi } from 'vitest';
import { validateChartRequest, buildYahooChartUrl } from '../../supabase/functions/market-chart/validate';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { fugleVolumeEvidence, prependUsHistory, readUsDailyVolumeOnce, verifiedUsDailyTotals, withUsDailyVolume, yahooVolumeEvidence } from '../src/market-data/volumeForecastFeed';
import { marketDateTime, getMarketProfile } from '../src/market-data/MarketProfile';
import { forecastVolume } from '../src/market-data/VolumeEstimator';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { EdgeYahooProvider, VolumeAccessUnavailable } from '../src/market-data/EdgeYahooProvider';
import { MarketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import type { MarketDataProvider } from '../src/market-data/MarketDataProvider';
import { createScreenerMarketProvider } from '../src/market-data/createScreenerMarketProvider';
import { claimUsDailyVolumeAttempt } from '../src/market-data/usDailyVolumeAttempt';
import { normalizeLive } from '../src/market-data/LiveQuotes';
import { verifiedStockPause } from '../src/ui/useStockVolumeForecast';

const symbol='AAPL', profile=getMarketProfile(symbol), day='2026-12-09';
const begin=marketDateTime(day,570,profile), end=begin+78*300;
function raw(times:number[], volumes:number[], changes:Record<string,unknown>={}) {
  const price=times.map(()=>150);
  return {chart:{error:null,result:[{meta:{symbol,currency:'USD',exchangeTimezoneName:'America/New_York',
    dataGranularity:'5m',instrumentType:'EQUITY',regularMarketTime:begin+3600,regularMarketPrice:150,
    currentTradingPeriod:{regular:{start:begin,end}},...changes},timestamp:times,
    indicators:{quote:[{open:price,high:price,low:price,close:price,volume:volumes}]}}]}};
}
const evidence=(source:ReturnType<typeof raw>,at:number)=>yahooVolumeEvidence(normalizeYahooResponse(source,at,'5m',symbol),symbol);
const bars=(n:number, date=day)=>Array.from({length:n},(_,i)=>marketDateTime(date,570,profile)+i*300);

describe('native US 5m volume provenance',()=>{
  it('a newer quote and wall clock cannot finalize the last delayed bucket',()=>{
    const e=evidence(raw(bars(4),[100,200,300,9_000_000]),begin+3600)!;
    expect(e.completedThrough).toBe(begin+3*300);
    expect(e.bars.filter(b=>b.time+300<=e.completedThrough).reduce((x,b)=>x+b.volume!,0)).toBe(600);
    expect(e.source).toBe('yahoo-us-rth');
  });
  it('rejects unidentified, mismatched, cross-feed, daily, duplicated and stale inputs',()=>{
    expect(evidence(raw(bars(2),[400,300],{dataGranularity:'1d'}),end)).toBeNull();
    expect(evidence(raw(bars(2),[400,300],{instrumentType:'INDEX'}),end)).toBeNull();
    const data=normalizeYahooResponse(raw([begin,begin,begin+300],[1,999,100]),end,'5m',symbol);
    expect(yahooVolumeEvidence(data,symbol)?.untrustedDates).toEqual([day]);
    expect(yahooVolumeEvidence({...data,source:'IEX'},symbol)).toBeNull();
    expect(yahooVolumeEvidence({...data,cacheStatus:'stale'},symbol)).toBeNull();
    expect(yahooVolumeEvidence(data,'MSFT')).toBeNull();
    expect(yahooVolumeEvidence({...data,nativeVolumeReceipt:undefined},symbol)).toBeNull();
  });
  it('78th bar requires provider boundary, never uses daily amount or a 16:00-start bar as shares',()=>{
    const v=Array(78).fill(100);
    expect(evidence(raw(bars(78),v,{regularMarketTime:end,regularMarketVolume:999999}),end+900)?.completedThrough).toBe(end-300);
    expect(evidence(raw(bars(78),v,{regularMarketTime:end,regularMarketVolume:7800}),end+60)?.completedThrough).toBe(end);
    const close=evidence(raw([...bars(78),end],[...v,0],{regularMarketTime:end,regularMarketPrice:150}),end+60)!;
    // The official close usually prints seconds to minutes late; a later day's quote still proves nothing.
    for (const [late,through] of [[2,end],[194,end],[7*3600,end-300]] as const)
      expect(evidence(raw([...bars(78),end],[...v,0],{regularMarketTime:end+late}),end+8*3600)?.completedThrough).toBe(through);
    expect(evidence(raw([...bars(78),end,end],[...v,0,500],{regularMarketTime:end}),end+60)?.completedThrough).toBe(end-300);
    expect(close.completedThrough).toBe(end); expect(close.bars.at(-1)?.time).toBe(end-300);
    expect(close.bars.reduce((n,b)=>n+b.volume!,0)).toBe(7800);
  });
  it('reads ETFs and the four indices with a volume, whose opening bar Yahoo reports as zero',()=>{
    const read=(name:string,type:string)=>yahooVolumeEvidence(normalizeYahooResponse(
      raw([...bars(78),end],[0,...Array(77).fill(100),0],{symbol:name,instrumentType:type,regularMarketTime:end+1826}),end+3600,'5m',name),name);
    for (const [name,type] of [['SPY','ETF'],['^GSPC','INDEX'],['^IXIC','INDEX'],['^DJI','INDEX'],['^NDX','INDEX']] as const) {
      const e=read(name,type)!;
      expect(e.completedThrough,name).toBe(end);
      expect(e.bars.reduce((n,b)=>n+b.volume!,0)).toBe(7700);
    }
    for (const [name,type] of [['^GSPC','EQUITY'],['^RUT','INDEX'],['^SOX','INDEX'],['^VIX','INDEX']] as const) expect(read(name,type),name).toBeNull();
  });
  it('extends preceding whole dates only; short backfill cannot invent missing volume',async()=>{
    const date='2026-12-08', current=evidence(raw([...bars(2,date),...bars(3)],[1,2,3,4,5]),end)!;
    const prior=evidence(raw([...bars(78,'2026-12-07'),...bars(78,date),...bars(4)],Array(160).fill(900)),end)!;
    const combined=prependUsHistory(current,prior);
    expect(combined.bars).toHaveLength(83);
    expect(combined.bars.slice(-5)).toEqual(current.bars);
    expect(prependUsHistory(current,{...prior,symbol:'MSFT'})).toBe(current);
    expect(prependUsHistory(current,current).bars).toEqual(current.bars);
    // A lookback fetched earlier may still contain a conflict corrected by the primary series.
    // No overlapping lookback bars are used: neither carry its stale TODAY nor lose its older conflict.
    expect(prependUsHistory(current,{...prior,untrustedDates:['2026-12-07',day]}).untrustedDates).toEqual(['2026-12-07']);
    const dates=['2026-12-07',date,day];
    const calendar=new MarketCalendarStore({fetcher:async()=>Response.json({version:1,generatedAt:day+'T00:00:00Z',validFrom:dates[0],validTo:day,
      markets:Object.fromEntries((['TW','US'] as const).map(m=>[m,{timezone:m==='TW'?'Asia/Taipei':'America/New_York',
        sessions:Object.fromEntries(dates.map(d=>[d,{open:marketDateTime(d,m==='TW'?540:570,getMarketProfile(m==='TW'?'2330.TW':'AAPL')),
          close:marketDateTime(d,m==='TW'?810:960,getMarketProfile(m==='TW'?'2330.TW':'AAPL')),earlyClose:false}]))}]))})});
    await calendar.ensure(end*1000);
    const f=forecastVolume({symbol,day,now:begin+1000,evidence:combined,calendar});
    expect(f).toMatchObject({currentCumVolume:7,estimatedFullDayVolume:null,refFullDayVolume:null});
  });
  it('long window cannot broaden ordinary chart endpoints or take caller-controlled dates',()=>{
    const q='symbol=AAPL&interval=5m&range=1mo&events=0&volumeLookback=us-v1';
    const v=validateChartRequest(new URLSearchParams(q)); expect(v.ok).toBe(true); if (!v.ok) return;
    const url=new URL(buildYahooChartUrl('query1.finance.yahoo.com',v.value,end*1000));
    expect(url.searchParams.get('period1')).toBe(String(end-56*86400));
    expect(url.searchParams.get('period2')).toBe(String(end));
    expect(url.searchParams.get('includePrePost')).toBe('false');
    expect(validateChartRequest(new URLSearchParams(q.replace('AAPL','^GSPC'))).ok).toBe(true);
    for(const bad of ['2330.TW','^TWII','^SOX']) expect(validateChartRequest(new URLSearchParams(q.replace('AAPL',bad))).ok).toBe(false);
    expect(validateChartRequest(new URLSearchParams(q+'&prepost=1')).ok).toBe(false);
  });
});

describe('private routes and external trading states',()=>{
  it('fails closed on missing entitlement or an old mixed quote payload; 5m stock history failure does not fall back to daily',async()=>{
    let status=403; const requests:string[]=[];
    const fetcher=vi.fn(async(input:RequestInfo|URL)=>{requests.push(String(input));return Response.json(status===200?raw(bars(2),[1,2]):{}, {status});});
    const p=new EdgeYahooProvider('https://example.test/market-chart',{fetcher,now:()=>end*1000,access:new MarketProxyAccess(staticTokenSource('test-device'))});
    const s=new AbortController().signal;
    await expect(p.getTwVolumeEvidence('2330.TW',s)).rejects.toBeInstanceOf(VolumeAccessUnavailable);
    status=200; await expect(p.getTwVolumeEvidence('2330.TW',s)).rejects.toThrow('未取得可驗證');
    status=503; await expect(p.getUsVolumeHistory(symbol,s)).rejects.toThrow();
    expect(requests).toHaveLength(3);expect(requests.some(u=>new URL(u).searchParams.get('interval')==='1d')).toBe(false);
    const denied=new EdgeYahooProvider('https://example.test/market-chart',{fetcher,access:new MarketProxyAccess(staticTokenSource(null))});
    await expect(denied.getTwVolumeEvidence('2330.TW',s)).rejects.toThrow();expect(requests).toHaveLength(3);
  });
  it('revalidates the same account and symbol on an open private post-close display, without requesting candles',async()=>{
    const fetcher=vi.fn(async (_input:RequestInfo|URL)=>Response.json({version:1,symbol:'2330.TW',authorized:true}));
    const provider=new EdgeYahooProvider('https://example.test/market-chart',{fetcher,access:new MarketProxyAccess(staticTokenSource('test-device'))});
    const signal=new AbortController().signal;
    await expect(provider.verifyTwVolumeAccess('2330.TW',signal)).resolves.toBeUndefined();
    const url=new URL(String(fetcher.mock.calls[0]![0]));
    expect(Object.fromEntries(url.searchParams)).toEqual({symbol:'2330.TW',volumeProfile:'fugle-5m-v1',accessOnly:'1'});
    fetcher.mockResolvedValueOnce(Response.json({version:1,symbol:'2454.TW',authorized:true}));
    await expect(provider.verifyTwVolumeAccess('2330.TW',signal)).rejects.toBeInstanceOf(VolumeAccessUnavailable);
    fetcher.mockResolvedValueOnce(Response.json({}, {status:403}));
    await expect(provider.verifyTwVolumeAccess('2330.TW',signal)).rejects.toBeInstanceOf(VolumeAccessUnavailable);
  });
  it('only marks a matching denial as confirmed; a 503, bad success receipt or switched account is not a refusal',async()=>{
    const stock = '2330.TW', signal = new AbortController().signal;
    const access = new MarketProxyAccess(staticTokenSource('account-a'));
    const fetcher = vi.fn<typeof fetch>();
    const provider = new EdgeYahooProvider('https://example.test/market-chart',{fetcher,access});
    fetcher.mockResolvedValueOnce(Response.json({status:'unavailable'}, {status:403}));
    await expect(provider.getTwVolumeEvidence(stock,signal)).rejects.toMatchObject({confirmed:true});
    fetcher.mockResolvedValueOnce(Response.json({version:1,symbol:stock,authorized:false}));
    await expect(provider.verifyTwVolumeAccess(stock,signal)).rejects.toMatchObject({confirmed:true});
    fetcher.mockResolvedValueOnce(Response.json({version:1,symbol:'2454.TW',authorized:true}));
    await expect(provider.verifyTwVolumeAccess(stock,signal)).rejects.toMatchObject({confirmed:false});
    fetcher.mockResolvedValueOnce(Response.json({error:{code:'origin_not_allowed'}}, {status:403}));
    await expect(provider.getTwVolumeEvidence(stock,signal)).rejects.toMatchObject({confirmed:false});
    fetcher.mockResolvedValueOnce(Response.json({status:'unavailable'}, {status:503}));
    await expect(provider.getTwVolumeEvidence(stock,signal)).rejects.not.toBeInstanceOf(VolumeAccessUnavailable);
    fetcher.mockRejectedValueOnce(new DOMException('timed out','TimeoutError'));
    await expect(provider.getTwVolumeEvidence(stock,signal)).rejects.not.toBeInstanceOf(VolumeAccessUnavailable);
    fetcher.mockImplementationOnce(async () => {
      access.useTokenSource(staticTokenSource('account-b'));
      return Response.json({status:'unavailable'}, {status:403});
    });
    await expect(provider.getTwVolumeEvidence(stock,signal)).rejects.toMatchObject({name:'AbortError'});
  });
  it('retains an exact prior-date quarantine without accepting a contradictory or future receipt',()=>{
    const stock='2330.TW', start=marketDateTime(day,540,getMarketProfile(stock));
    const packet={version:1,source:'fugle-tw-regular-lot-5m',symbol:stock,date:day,asOf:start+500,
      completedThrough:start+300,unit:'shares',bars:[{time:start,volume:2000}]};
    const quarantine=['2026-12-04','2026-12-07'];
    expect(fugleVolumeEvidence({...packet,untrustedDates:quarantine},stock,start+501)?.evidence)
      .toMatchObject({untrustedDates:quarantine,bars:packet.bars});
    for(const bad of [[day],['2026-11-31'],['2025-12-07'],[quarantine[0],quarantine[0]],[...quarantine].reverse(),'2026-12-07'])
      expect(fugleVolumeEvidence({...packet,untrustedDates:bad},stock,start+501)).toBeNull();
    const conflictingBar={time:marketDateTime(quarantine[0],540,getMarketProfile(stock)),volume:10_000};
    expect(fugleVolumeEvidence({...packet,untrustedDates:quarantine,bars:[conflictingBar,...packet.bars]},stock,start+501)).toBeNull();
  });
  it('does not trust a stale or differently scoped private packet or a mismatched/stale halt',()=>{
    const s='2330.TW',start=marketDateTime(day,540,getMarketProfile(s));
    const packet={version:1,source:'fugle-tw-regular-lot-5m',symbol:s,date:day,asOf:start+500,completedThrough:start+300,unit:'shares',bars:[{time:start,volume:2000}]};
    expect(fugleVolumeEvidence(packet,s,start+501)?.evidence.bars[0].volume).toBe(2000);
    expect(fugleVolumeEvidence({...packet,historyUnavailable:true},s,start+501)?.evidence).toMatchObject({historyUnavailable:true,bars:packet.bars});
    expect(fugleVolumeEvidence({...packet,historyUnavailable:'false'},s,start+501)).toBeNull();
    expect(fugleVolumeEvidence({...packet,unit:'lots'},s,start+501)).toBeNull();
    expect(fugleVolumeEvidence({...packet,bars:[{time:start+300,volume:99999}]},s,start+501)).toBeNull();
    expect(fugleVolumeEvidence(packet,'2454.TW',start+501)).toBeNull();
    expect(fugleVolumeEvidence(packet,s,start+86400)).toBeNull();
    const q={symbol,asOf:begin,price:200,change:5,changePercent:2,tradingPause:{reason:'US_LULD_HALTED' as const,observedAt:begin+600}};
    expect(verifiedStockPause(symbol,q,begin+620)).toBe(true);
    expect(verifiedStockPause('MSFT',q,begin+620)).toBe(false);
    expect(verifiedStockPause(symbol,q,begin+990)).toBe(false);
    expect(verifiedStockPause(symbol,{...q,tradingPause:undefined},begin+620)).toBe(false);
  });
});

describe('native US daily volume evidence and bounded acquisition',()=>{
  const previous = '2026-12-08', priorOpen = marketDateTime(previous,570,profile);
  const calendar = {sessionForDate:(_market:string,date:string)=>{
    const opened = date === day ? begin : date === previous ? priorOpen : 0;
    return opened ? {open:opened,close:opened+78*300,earlyClose:false} : null;
  }};
  const storage = () => {
    const values=new Map<string,string>();
    return {getItem:(k:string)=>values.get(k) ?? null,setItem:(k:string,v:string)=>values.set(k,v)};
  };
  const allowed = async ()=>true, current = ()=>true;
  const dailyRaw = (time=begin+3600, changes:Record<string,unknown>={}, times=[priorOpen,begin], volumes=[20_000,30_000]) =>
    raw(times,volumes,{dataGranularity:'1d',regularMarketTime:time,regularMarketVolume:30_000,...changes});
  const receipt=(source:ReturnType<typeof raw>,at:number,forSymbol=symbol)=>
    normalizeYahooResponse(source,at,'1D',forSymbol).nativeDailyVolumeReceipt;
  it('accepts completed dated native rows, not a same-day snapshot that later ages past the close',()=>{
    const snapshot=receipt(dailyRaw(),begin+3660)!;
    expect(verifiedUsDailyTotals(snapshot,symbol,end+600,calendar)).toEqual({[previous]:20_000});
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end),end+60),symbol,end+60,calendar)).toEqual({[previous]:20_000,[day]:30_000});
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end,{regularMarketVolume:29_999}),end+60),symbol,end+60,calendar)).toEqual({[previous]:20_000});
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end,{postMarketTime:end}),end+60),symbol,end+60,calendar)).toEqual({[previous]:20_000});
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end),end+60),symbol,end-60,calendar)).toEqual({});
    expect(verifiedUsDailyTotals(snapshot,'MSFT',end+60,calendar)).toEqual({});
  });
  it('rejects unsupported daily metadata and ambiguous or missing native amounts; carries raw receipt through live feeds',()=>{
    expect(receipt(dailyRaw(end,{dataGranularity:'5m'}),end+60)).toBeUndefined();
    expect(receipt(dailyRaw(end,{instrumentType:'INDEX'}),end+60)).toBeUndefined();
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end,{atlasIntradayFill:[previous]}),end+60),symbol,end+60,calendar)).toEqual({[day]:30_000});
    expect(receipt(dailyRaw(end,{atlasIntradayFill:true}),end+60)).toBeUndefined();
    const duplicated=receipt(dailyRaw(end,{},[priorOpen,priorOpen+60,begin],[20_000,20_000,30_000]),end+60);
    expect(verifiedUsDailyTotals(duplicated,symbol,end+60,calendar)).toEqual({[day]:30_000});
    expect(verifiedUsDailyTotals(receipt(dailyRaw(end,{},[priorOpen,begin],[0,30_000]),end+60),symbol,end+60,calendar)).toEqual({[day]:30_000});
    const live=normalizeLive(dailyRaw(end),symbol,end+60)!;
    expect(verifiedUsDailyTotals(live.nativeDailyVolumeReceipt,symbol,end+60,calendar)).toEqual({[previous]:20_000,[day]:30_000});
  });
  it('never mixes SOXX daily volume with SOX 5m; SOXX same-source proof attaches to both legs only',()=>{
    const soxx=receipt(dailyRaw(end,{symbol:'SOXX',instrumentType:'ETF'}),end+60,'SOXX')!;
    const base={symbol:'SOXX',market:'US' as const,source:'yahoo-us-rth' as const,bars:[],asOf:end,completedThrough:end};
    expect(withUsDailyVolume(base,'^SOX',[soxx],end+60,calendar).dailyTotals).toEqual({[previous]:20_000,[day]:30_000});
    const index={...base,symbol:'^SOX'};
    expect(withUsDailyVolume(index,'^SOX',[soxx],end+60,calendar)).toBe(index);
    expect(withUsDailyVolume({...base,symbol:'^NDX'},'^NDX',[soxx],end+60,calendar).dailyTotals).toBeUndefined();
    expect(withUsDailyVolume(base,'^SOX',[receipt(dailyRaw(end),end+60)],end+60,calendar)).toBe(base);
  });
  it('accepts only verified native USD index identities (NDX excluded), and requires the SOXX ETF identity',()=>{
    for (const ticker of ['^GSPC','^IXIC','^DJI']) {
      const index=receipt(dailyRaw(end,{symbol:ticker,instrumentType:'INDEX'}),end+60,ticker);
      const base={symbol:ticker,market:'US' as const,source:'yahoo-us-rth' as const,bars:[],asOf:end,completedThrough:end};
      expect(withUsDailyVolume(base,ticker,[index],end+60,calendar).dailyTotals).toEqual({[previous]:20_000,[day]:30_000});
      expect(receipt(dailyRaw(end,{symbol:ticker,instrumentType:'EQUITY'}),end+60,ticker)).toBeUndefined();
    }
    expect(receipt(dailyRaw(end,{symbol:'^NDX',instrumentType:'INDEX'}),end+60,'^NDX')).toBeUndefined();
    expect(receipt(dailyRaw(end,{symbol:'^SOX',instrumentType:'INDEX'}),end+60,'^SOX')).toBeUndefined();
    expect(receipt(dailyRaw(end,{symbol:'SOXX',instrumentType:'EQUITY'}),end+60,'SOXX')).toBeUndefined();
    const late=end+1800;
    const delayedIndex=receipt(dailyRaw(late,{symbol:'^GSPC',instrumentType:'INDEX'}),late+60,'^GSPC');
    expect(verifiedUsDailyTotals(delayedIndex,'^GSPC',late+60,calendar)).toEqual({[previous]:20_000,[day]:30_000});
    const delayedEtf=receipt(dailyRaw(late,{symbol:'SOXX',instrumentType:'ETF'}),late+60,'SOXX');
    expect(verifiedUsDailyTotals(delayedEtf,'SOXX',late+60,calendar)).toEqual({[previous]:20_000});
    const afterHoursIndex=receipt(dailyRaw(late,{symbol:'^GSPC',instrumentType:'INDEX',postMarketTime:late}),late+60,'^GSPC');
    expect(verifiedUsDailyTotals(afterHoursIndex,'^GSPC',late+60,calendar)).toEqual({[previous]:20_000});
  });
  it('uses the existing Yahoo daily provider and native cache, with no secondary interval or source',async()=>{
    const fetcher=vi.fn(async (_input:RequestInfo|URL)=>Response.json(dailyRaw(end)));
    const provider=createScreenerMarketProvider({proxyUrl:'https://example.test/market-chart',archive:false,cache:false,
      fetcher,now:()=> (end+60)*1000,access:new MarketProxyAccess(staticTokenSource('test-device'))});
    const read=await readUsDailyVolumeOnce(provider,symbol,day,'a',allowed,current);
    expect(verifiedUsDailyTotals(read,symbol,end+60,calendar)).toEqual({[previous]:20_000,[day]:30_000});
    await expect(readUsDailyVolumeOnce(provider,symbol,day,'a',allowed,current)).resolves.toBe(read);
    await expect(provider.getUsDailyVolume!(symbol,new AbortController().signal)).resolves.toEqual(read);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(new URL(String(fetcher.mock.calls[0]![0])).searchParams.get('interval')).toBe('1d');
  });
  it('persists only the claim, retains failed attempts across a provider/document reload, rolls on the next trading date',async()=>{
    const local=storage();
    const reserve=async (s:string,d:string)=>claimUsDailyVolumeAttempt(local,s,d);
    const getUsDailyVolume=vi.fn().mockRejectedValue(new Error('offline'));
    const instance=()=>({id:'daily-test',getUsDailyVolume} as unknown as MarketDataProvider);
    await expect(readUsDailyVolumeOnce(instance(),symbol,day,'a',reserve,current)).resolves.toBeUndefined();
    await expect(readUsDailyVolumeOnce(instance(),symbol,day,'a',reserve,current)).resolves.toBeUndefined();
    expect(getUsDailyVolume).toHaveBeenCalledTimes(1);
    expect(local.getItem('us-daily-volume-attempt-v1')).toBe(JSON.stringify({day,symbols:[symbol]}));
    await readUsDailyVolumeOnce(instance(),symbol,'2026-12-10','a',reserve,current);
    expect(getUsDailyVolume).toHaveBeenCalledTimes(2);
    expect(local.getItem('us-daily-volume-attempt-v1')).toBe(JSON.stringify({day:'2026-12-10',symbols:[symbol]}));
    // Failure to persist is fail-closed, not an excuse to fetch every minute.
    const blocked={getItem:()=>null,setItem:()=>{throw new Error('denied');}};
    await readUsDailyVolumeOnce(instance(),symbol,day,'a',async(s,d)=>claimUsDailyVolumeAttempt(blocked,s,d),current);
    expect(getUsDailyVolume).toHaveBeenCalledTimes(2);
    await readUsDailyVolumeOnce(instance(),symbol,day,'a',allowed,()=>false);
    expect(getUsDailyVolume).toHaveBeenCalledTimes(2);
  });
  it('one native read per symbol, trading date, including concurrent consumers, failures and remounts',async()=>{
    const getUsDailyVolume=vi.fn().mockRejectedValueOnce(new Error('rate limit')).mockResolvedValue(receipt(dailyRaw(end),end+60));
    const provider={id:'daily-test',getUsDailyVolume} as unknown as MarketDataProvider;
    const first=readUsDailyVolumeOnce(provider,symbol,day,'a',allowed,current);
    expect(readUsDailyVolumeOnce(provider,symbol,day,'a',allowed,current)).toBe(first);
    await expect(first).resolves.toBeUndefined();
    await expect(readUsDailyVolumeOnce(provider,symbol,day,'a',allowed,current)).resolves.toBeUndefined();
    await expect(readUsDailyVolumeOnce(provider,symbol,day,'b',allowed,current)).resolves.toBeUndefined();
    expect(getUsDailyVolume).toHaveBeenCalledTimes(1);
    const next=readUsDailyVolumeOnce(provider,symbol,'2026-12-10','a',allowed,current);
    expect(readUsDailyVolumeOnce(provider,symbol,'2026-12-10','a',allowed,current)).toBe(next);
    await expect(next).resolves.toMatchObject({symbol});
    expect(getUsDailyVolume).toHaveBeenCalledTimes(2);
  });
});
