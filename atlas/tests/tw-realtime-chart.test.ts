import { afterEach, describe, expect, it, vi } from 'vitest';
import { EdgeYahooProvider } from '../src/market-data/EdgeYahooProvider';
import { MarketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import { getMarketProfile, type MarketDataProvider } from '../src/market-data/MarketDataProvider';
import { readWorkspaceBars, supportsTwRealtime } from '../src/market-data/twRealtime';
import { sameTimeVolume } from '../src/market-data/SameTimeVolume';
import { taiwanCandleCoverage } from '../src/market-data/taiwanIntradayClock';
import { createScreenerMarketProvider } from '../src/market-data/createScreenerMarketProvider';

const at = (d: string) => Date.parse(d + '+08:00') / 1000;
const t = at('2026-12-08T09:10:00'), now = (t + 15) * 1000;
const signal = () => new AbortController().signal;
const code = '6488.TWO';
const payload = (meta: Record<string, unknown>) => {
  const timestamp = [-86400,-86400+300,-86400+600,0,300,600].map(n => t - 600 + n);
  return { chart: { result: [{ meta: { symbol: code, currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei',
    regularMarketTime: t - 300, regularMarketPrice: 105, ...meta }, timestamp, indicators: {quote:[{
      open:timestamp.map(()=>106),high:timestamp.map(()=>109),low:timestamp.map(()=>105),
      close:timestamp.map(()=>108),volume:timestamp.map(()=>1000),
    }]}}] } };
};
const real = { atlasRealtime: 'fugle', atlasRealtimeVerified: true, atlasRealtimeCheck: { verified: true, overlapBars: 2 }, atlasRealtimeVolumeUnit: 'shares', atlasRealtimeVolumeComparable: false, atlasRealtimeFormingAt: t };
function edge(getMeta: () => Record<string,unknown>) {
  const access = new MarketProxyAccess(staticTokenSource('fixture'));
  const fetcher = vi.fn<typeof fetch>(async (url) => new Response(JSON.stringify(
    String(url).includes('accessOnly=1') ? {version:1,authorized:true,symbol:getMeta().symbol} :
    String(url).includes('series/index.json') ? { version: 1, symbols: [] } : payload(getMeta()),
  )));
  const options = { fetcher, access, now: () => now };
  const endpoint = 'https://unit.test/market-chart';
  return { fetcher, access, edge: new EdgeYahooProvider(endpoint, options),
    cached: createScreenerMarketProvider({ ...options, cache: {dbName:'tw-realtime-test'}, archive: false, proxyUrl: endpoint, reportBase: '/report/' }) };
}
afterEach(() => vi.restoreAllMocks());
describe('private Taiwan intraday chart capability', () => {
  it.each(['^TWII','^TWOII'])('routes %s intraday through a separate private capability with no share volume cache',async symbol=>{
    const {cached,fetcher}=edge(()=>({...real,symbol,instrumentType:'INDEX',atlasRealtimeVolumeUnit:undefined}));
    const frames=await cached.getSymbolTimeframes!(symbol);
    for (const tf of ['5m','15m','30m','1H'] as const) expect(frames).toContain(tf);
    for (let i=0;i<2;i++) {
      const chart=await readWorkspaceBars(cached,symbol,'5m',signal(),true);
      expect(chart.realtime).toMatchObject({kind:'fugle',comparableShares:false});
    }
    const requests=fetcher.mock.calls.filter(([url])=>String(url).includes('twRealtime='));
    expect(requests).toHaveLength(2);
    expect(requests.every(([,init])=>init?.cache==='no-store')).toBe(true);
  });
  it('requests only the visible eligible chart; alert/hidden/US/index/daily reads remain public', async () => {
    const p = {getBars:vi.fn(),refreshBars:vi.fn(),getTwChartBars:vi.fn()} as unknown as MarketDataProvider;
    for (const s of ['2330.TW','6488.TWO','0050.TW','00631L.TW','00982B.TWO'])
      for (const tf of ['5m','15m','30m','1H'] as const) await readWorkspaceBars(p,s,tf,signal(),true);
    expect(p.getTwChartBars).toHaveBeenCalledTimes(20);
    for (const s of ['^TWII','^TWOII','AAPL','020001.TW','035001.TW']) expect(supportsTwRealtime(s,'5m')).toBe(false);
    await readWorkspaceBars(p,code,'5m',signal(),false); await readWorkspaceBars(p,code,'1D',signal(),true,true);
    expect(p.getBars).toHaveBeenCalledOnce(); expect(p.refreshBars).toHaveBeenCalledOnce();
  });

  it('requests the grant each time, never replays privileged data after revocation and isolates public cached reads', async () => {
    let meta: Record<string,unknown> = {};
    const { cached, fetcher } = edge(() => meta);
    const publicBefore = await cached.getBars(code,'5m'); expect(publicBefore.dataState).toBe('delayed');
    meta = real;
    const result = await readWorkspaceBars(cached,code,'5m',signal(),true);
    expect(result.dataState).toBe('live'); expect(result.bars.at(-1)?.volume).toBe(1000);
    expect(taiwanCandleCoverage(result,'5m',getMarketProfile(code),now/1000)).toBe('富果即時 · 最後 K 棒 09:10–09:15 台北 · 區間尚未結束 · 尚未定稿');
    expect(sameTimeVolume(result,code,now/1000)).toMatchObject({status:'unavailable',volumeUnverified:true});
    meta = { atlasRealtime:'unavailable' };
    expect((await readWorkspaceBars(cached,code,'5m',signal(),true,true)).source).toContain('Yahoo 延遲約 20 分（即時來源暫不可用）');
    const publicAfter = await cached.getBars(code,'5m'); expect(publicAfter.realtime).toBeUndefined();
    const calls = fetcher.mock.calls.filter(([u])=>String(u).includes('twRealtime='));
    expect(calls).toHaveLength(2);
    for (const [url, init] of calls) {
      expect(new URL(String(url)).searchParams.get('twVolume')).toBe('v1');
      expect(init?.cache).toBe('no-store');
    }
  });

  it('legacy Edge ignores opt-in; safe reasons cannot echo arbitrary upstream text', async () => {
    const { edge: e } = edge(()=>({}));
    expect((await e.getTwChartBars(code,'15m',signal())).realtime).toEqual({kind:'yahoo',reason:'legacy'});
    const legacyDenied = edge(()=>({atlasRealtime:'not-authorized'}));
    expect((await legacyDenied.edge.getTwChartBars(code,'5m',signal())).source).toContain('Yahoo 延遲約 20 分（即時來源暫不可用）');
    const other = edge(()=>({atlasRealtime:'sensitive-upstream-message'}));
    expect((await other.edge.getTwChartBars(code,'5m',signal())).source).not.toMatch(/sensitive|upstream/);
  });

  it.each([
    {verified:false,check:{overlapBars:0}}, {verified:undefined,check:undefined}, {verified:undefined,check:{overlapBars:3}},
    {verified:'true',check:{overlapBars:3}}, {verified:true,check:{overlapBars:0}}, {verified:true,check:{verified:false,overlapBars:2}},
  ])('keeps uncorroborated Fugle bars visibly separate from verified bars', async ({verified,check}) => {
    const {edge:e}=edge(()=>({...real, atlasRealtimeVerified:verified, atlasRealtimeCheck:check}));
    const r=await e.getTwChartBars(code,'5m',signal());
    expect(r.source).toContain('富果即時（未交叉驗證）');
    expect(taiwanCandleCoverage(r,'5m',getMarketProfile(code),now/1000)).toContain('富果即時（未交叉驗證） · 最後 K 棒 09:10–09:15 台北');
    expect(sameTimeVolume(r,code,now/1000).status).toBe('unavailable');
  });

  it('will not publish unsolicited real-time content to normal readers or use an account-switched response',async()=>{
    const {edge:e,fetcher,access}=edge(()=>real);
    await expect(e.getBars(code,'5m')).rejects.toThrow('未要求');
    fetcher.mockImplementationOnce(async()=>{ access.useTokenSource(staticTokenSource('other-fixture')); return new Response(JSON.stringify(payload(real))); });
    await expect(e.getTwChartBars(code,'5m',signal())).rejects.toMatchObject({name:'AbortError'});
  });

  it('only uses comparable volume for a mixed-source ratio; an explicit #651 conflict still wins',async()=>{
    const {edge:e}=edge(()=>({...real, atlasRealtimeVolumeComparable:true}));
    const result=await e.getTwChartBars(code,'5m',signal());
    expect(sameTimeVolume(result,code,now/1000)).toMatchObject({status:'ok',ratio:1});
    expect(sameTimeVolume({...result,volumeConflictDates:['2026-12-08']},code,now/1000)).toMatchObject({status:'unavailable',reason:expect.stringContaining('同場累計不符')});
    const noUnit=edge(()=>({...real,atlasRealtimeVolumeComparable:true,atlasRealtimeVolumeUnit:'lots'}));
    expect(sameTimeVolume(await noUnit.edge.getTwChartBars(code,'5m',signal()),code,now/1000).status).toBe('unavailable');
  });
});

describe('index grant scope and cooldown',()=>{
  it('hides TPEx intraday until authorized and shares only denials across index routes for this account',async()=>{
    let clock=now, allowed=false, probes=0, privateCharts=0, publicCharts=0;
    const access=new MarketProxyAccess(staticTokenSource('account-a'));
    const fetcher:typeof fetch=async (input,init)=>{
      const params=new URL(String(input)).searchParams;
      if(params.has('accessOnly')) probes++;
      else if(params.has('twRealtime')) privateCharts++;
      else { publicCharts++; return Response.json(payload({symbol:'^TWII',instrumentType:'INDEX'})); }
      expect(init?.cache).toBe('no-store');
      if(!allowed) return Response.json({status:'unavailable'},{status:403});
      if(params.has('accessOnly')) return Response.json({version:1,authorized:true,symbol:'^TWOII'});
      return Response.json(payload({...real,symbol:params.get('symbol'),instrumentType:'INDEX'}));
    };
    const p=createScreenerMarketProvider({proxyUrl:'https://offline.test/',fetcher,now:()=>clock,access,cache:false,archive:false});
    const frames=()=>p.getSymbolTimeframes!('^TWOII');
    const chart=()=>readWorkspaceBars(p,'^TWII','5m',signal(),true);
    const denied=vi.fn(), stop=p.onTwIndexDenied!(denied);
    expect(await frames()).toEqual(['1D','1W','1M']);
    expect(await frames()).toEqual(['1D','1W','1M']);
    expect((await chart()).realtime?.kind).toBe('yahoo');
    expect([probes,privateCharts,publicCharts]).toEqual([1,0,1]);
    allowed=true;
    access.useTokenSource(staticTokenSource('account-b'));
    expect(await frames()).toContain('5m');
    expect((await chart()).realtime?.kind).toBe('fugle');
    allowed=false;
    expect((await chart()).realtime?.kind).toBe('yahoo');
    expect(denied).toHaveBeenCalledTimes(2);
    clock+=60_000;
    expect((await chart()).realtime?.kind).toBe('yahoo');
    expect(await frames()).toEqual(['1D','1W','1M']);
    expect([probes,privateCharts,publicCharts]).toEqual([2,2,3]);
    allowed=true;
    clock+=120_000;
    expect(await frames()).toContain('5m');
    expect((await chart()).realtime?.kind).toBe('fugle');
    expect([probes,privateCharts]).toEqual([3,3]);
    stop();
  });
  it('cannot reuse a positive capability after revocation; a failed recheck is reported as unknown, not as a refusal',async()=>{
    let code=200;
    const p=createScreenerMarketProvider({proxyUrl:'https://offline.test/',access:new MarketProxyAccess(staticTokenSource('test')),
      fetcher:async()=>Response.json(code===200?{version:1,symbol:'^TWOII',authorized:true}:{status:'unavailable'},{status:code})});
    const frames=()=>p.getSymbolTimeframes!('^TWOII');
    expect(await frames()).toContain('1H');
    const denied=vi.fn(), stop=p.onTwIndexDenied!(denied);
    code=503;
    await expect(frames()).rejects.toThrow('量能來源暫不可用');
    expect(denied).not.toHaveBeenCalled();
    code=200;
    expect(await frames()).toContain('1H');
    code=403;
    expect(await frames()).toEqual(['1D','1W','1M']);
    expect(denied).toHaveBeenCalledTimes(1);
    stop();
    await expect(readWorkspaceBars(p,'^TWOII','5m',signal(),true)).rejects.toMatchObject({confirmed:true});
  });
  it('keeps TWII delayed outside the session without caching a permission denial',async()=>{
    let calls=0;
    const e=new EdgeYahooProvider('https://offline.test/',{now:()=>now,access:new MarketProxyAccess(staticTokenSource('test')),
      fetcher:async input=>{
        if(String(input).includes('twRealtime')) {
          calls++;
          return Response.json({status:'unavailable',reason:'outside-session'},{status:503});
        }
        return Response.json(payload({symbol:'^TWII',instrumentType:'INDEX'}));
      }});
    for(let i=0;i<2;i++) expect((await e.getTwChartBars('^TWII','5m',signal())).realtime?.kind).toBe('yahoo');
    expect(calls).toBe(2);
  });
});
