import { mayUseFugleAsSecondary, proveFugleSecondaryGrant } from '../../supabase/functions/_shared/fugleSelfGrant';
import * as accountIdentity from '../../supabase/functions/_shared/accountIdentity';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { describe, expect, it, vi } from 'vitest';
import * as validation from '../../supabase/functions/market-chart/validate';
import * as listed from '../../supabase/functions/market-chart/listed-flow';
import * as analysts from '../../supabase/functions/market-chart/analyst-eps';
import * as mexc from '../../supabase/functions/market-chart/mexc';
import { EdgeYahooProvider } from '../src/market-data/EdgeYahooProvider';
import { MarketCalendarStore, parseMarketCalendar } from '../src/market-data/MarketCalendar';
import { forecastVolume } from '../src/market-data/VolumeEstimator';
import { MarketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import { coloredVolume } from '../src/indicators/Volume';
import * as fugle from '../../supabase/functions/market-chart/fugle';
import * as verifiedVolume from '../../supabase/functions/market-chart/tw-five-minute-volume';
import * as mis from '../../supabase/functions/market-chart/twse-mis';
import { tpexIndexDaily } from '../../supabase/functions/market-chart/tpex-index-daily';
import * as access from '../../supabase/functions/market-chart/access';
import * as deviceSession from '../../supabase/functions/_shared/deviceSession';
import * as lineIdToken from '../../supabase/functions/_shared/lineIdToken';
import * as storageAccess from '../../supabase/functions/_shared/storageAccess';
import { MIS_NOW, MIS_TODAY, misRows, misYahoo } from './fixtures/twse-mis';

const ADMIN = storageAccess.DEFAULT_ADMIN_LINE_ID;
const USER = 'U11111111111111111111111111111111';
const CLOUD = 'U22222222222222222222222222222222';
const DEVICE = 'U33333333333333333333333333333333';
/** Fake LINE ID tokens accepted by the fake LINE verify endpoint. */
const LINE_TOKENS: Record<string, string> = { 'line-token-user-0001': USER, 'line-token-cloud-001': CLOUD, 'line-token-admin-001': ADMIN };
const DEVICE_TOKEN = 'atlasdev.' + 'd'.repeat(43);
type QuotaLimits = access.QuotaLimits;

/**
 * In-memory stand-in for public.atlas_market_chart_quota with the same semantics as the SQL: count the
 * user window, user day and site day in order; a refused request is uncounted again.
 */
function fakeQuotaDatabase() {
  const counts = new Map<string, number>();
  let failing = false;
  const rpcCalls: Record<string, unknown>[] = [];
  const bump = (key: string, by: number) => { const next = (counts.get(key) ?? 0) + by; counts.set(key, next); return next; };
  const rpc = async (name: string, parameters: Record<string, unknown>) => {
    if (name === 'atlas_device_session') {
      return parameters.operation === 'use'
        ? { data: { status: 'active', userId: DEVICE }, error: null }
        : { data: null, error: { code: 'XX000' } };
    }
    if (name !== access.QUOTA_RPC) throw new Error('unexpected rpc ' + name);
    rpcCalls.push(parameters);
    if (failing) return { data: null, error: { code: '42883' } };
    const user = String(parameters.user_id);
    const touched: string[] = [];
    const step = (key: string, limit: number) => { touched.push(key); return bump(key, 1) > limit; };
    let code: string | null = null;
    if (step(`${user}:window`, Number(parameters.window_limit))) code = 'USER_WINDOW';
    else if (step(`${user}:day`, Number(parameters.daily_limit))) code = 'USER_DAILY';
    else if (step('site:day', Number(parameters.site_limit)) && !parameters.site_exempt) code = 'SITE_DAILY';
    if (!code) return { data: { allowed: true }, error: null };
    for (const key of touched) bump(key, -1);
    return { data: { allowed: false, code, retryAfterSeconds: code === 'USER_WINDOW' ? 120 : 3600 }, error: null };
  };
  return { rpc, rpcCalls, counts, fail: (value: boolean) => { failing = value; } };
}

function harness(options: { analystResponse?: (url: URL, init?: RequestInit) => Response; listedResponse?: (url: URL, init?: RequestInit) => Response; now?: number; fail?: string; fill?: boolean; chartResponse?: (symbol:string, url:URL) => Response; yahooStatus?: Record<string, number>; limits?: QuotaLimits; env?: Record<string, string>; warrants?: unknown[]; mexcResponse?: () => Response; fugleResponse?: (url: URL) => Response; fugleAdmission?: boolean; linkedLine?: string | null; tpexResponse?: () => Response; secondary?: { key: string | null; missingTable?: boolean; lookup?: () => unknown } } = {}) {
  let now = options.now ?? MIS_NOW;
  let fail = options.fail;
  let serve!: (request: Request) => Promise<Response>;
  const calls: URL[] = [];
  const lineCalls: string[] = [];
  const mexcCalls: { url: URL; init?: RequestInit }[] = [];
  const fetcher: typeof fetch = async (input, init) => {
    const url = new URL(String(input)); calls.push(url);
    if (options.analystResponse) { if (url.hostname.endsWith('.yahoo.com')) return options.analystResponse(url, init); }
    if (options.listedResponse && ['openapi.twse.com.tw', 'api.finmindtrade.com'].includes(url.hostname))
      return options.listedResponse(url, init);
    if (url.href === lineIdToken.LINE_VERIFY_URL) {
      const token = new URLSearchParams(String(init?.body)).get('id_token')!;
      lineCalls.push(token);
      return LINE_TOKENS[token] ? Response.json({ sub: LINE_TOKENS[token] }) : Response.json({ error: 'invalid_request' }, { status: 400 });
    }
    if (url.hostname === 'api.fugle.tw' && options.fugleResponse) return options.fugleResponse(url);
    if (url.hostname === 'api.mexc.com') {
      mexcCalls.push({ url, init });
      if (!options.mexcResponse) throw new Error('Unexpected MEXC call');
      return options.mexcResponse();
    }
    if (url.hostname === 'www.tpex.org.tw') return options.tpexResponse?.() ?? new Response(null, { status: 503 });
    if (url.hostname === 'mis.twse.com.tw') {
      if (fail === 'network' || fail === 'timeout') throw new DOMException('fixture failure', 'AbortError');
      if (fail === 'http') return new Response('offline', { status: 503 });
      if (fail === 'json') return new Response('{');
      if (fail === 'shape') return Response.json({ msgArray: {} });
      if (fail === 'api') return Response.json({ rtcode: '5000', msgArray: misRows() });
      return Response.json({ msgArray: options.warrants ?? misRows().map(row => fail === 'stale' ? { ...row, d: '20261104' } : row) });
    }
    if (!validation.YAHOO_HOSTS.includes(url.hostname as typeof validation.YAHOO_HOSTS[number])) throw new Error('Unexpected network in offline fixture');
    const symbol = decodeURIComponent(url.pathname.split('/').at(-1)!);
    const yahooStatus = options.yahooStatus?.[symbol] ?? (symbol === '^TWOII' ? 404 : undefined);
    if (yahooStatus) return new Response('', { status: yahooStatus });
    if (options.chartResponse) return options.chartResponse(symbol, url);
    const raw = misYahoo(symbol, true);
    if (options.fill && symbol === '^TWII') {
      const r = raw.chart.result[0]!, q = r.indicators.quote[0]!;
      if (url.searchParams.get('interval') === '5m') {
        r.timestamp = [MIS_TODAY - 86400, MIS_TODAY - 86400 + 300];
        r.indicators.quote[0] = { open: [42900, 42920], high: [42940, 42960], low: [42890, 42910], close: [42920, 42948.91], volume: [100, 200] };
      } else for (const field of Object.values(q)) field[1] = null;
    }
    return Response.json(raw);
  };
  // Test dependency injection: every fetch, including the adapter's fetch, stays in this fixture.
  class BoundMis extends mis.TwseMisClient {
    constructor() { super({ fetcher, now: () => now, sleep: async (ms) => { now += ms; } }); }
  }
  class Clock extends Date { static now() { return now; } }
  const quota = fakeQuotaDatabase();
  const modes: Record<string, storageAccess.StorageMode> = { [CLOUD]: 'cloud', [DEVICE]: 'device' };
  const env: Record<string, string> = { SUPABASE_URL: 'https://db.offline.test', SUPABASE_SERVICE_ROLE_KEY: 'service-role-fixture', LINE_LOGIN_CHANNEL_ID: '1234567890', ...options.env };
  const source = readFileSync(new URL('../../supabase/functions/market-chart/index.ts', import.meta.url), 'utf8')
    .replace(/^import[\s\S]*?from "[^"]+";\r?\n/gm, '');
  const warn = vi.fn();
  runInNewContext(transformSync(source, { loader: 'ts', target: 'es2022', format: 'cjs' }).code, {
    ...validation, ...fugle, mayUseFugleAsSecondary, proveFugleSecondaryGrant, ...verifiedVolume, ...listed, ...analysts, ...mexc, ...mis,
    TwseMisClient: BoundMis, tpexIndexDaily: (at: number) => tpexIndexDaily(at, fetcher),
    ...accountIdentity, ...deviceSession, ...storageAccess,
    ...access, createMarketChartGate: (deps: access.GateDependencies) => access.createMarketChartGate({ ...deps, limits: options.limits ?? deps.limits }),
    verifyLineIdTokenWith: (token: string, verify: lineIdToken.LineVerifyOptions) => lineIdToken.verifyLineIdTokenWith(token, { ...verify, fetcher }),
    createClient: () => ({
      auth: { getUser: async () => ({ data:{ user:{id:'11111111-1111-1111-1111-111111111111',email:'fixture@example.test',email_confirmed_at:'2026-01-01'} },error:null }) },
      rpc: (name: string, args: Record<string, unknown>) => name === 'atlas_claim_fugle_request'
        ? { abortSignal: () => Promise.resolve({ data: options.fugleAdmission, error: null }) }
        : name === 'atlas_fugle_index_cache'
          ? { abortSignal: async () => ({data:args.token ? true : {lease:'test'},error:null}) }
          : quota.rpc(name, args),
      from(name: string) {
        if (name === 'atlas_fugle_self_grant') {
          const filters = new Map<string, string>();
          const q = { eq: (column: string, value: string) => { filters.set(column, value); return q; },
            abortSignal: () => q, maybeSingle: async () => {
              if (options.secondary?.lookup) return options.secondary.lookup();
              if (options.secondary?.missingTable) return { data: null, error: { code: '42P01' } };
              const key = options.secondary?.key;
              return { data: key && filters.get('owner_key') === ADMIN && filters.get('secondary_key') === key ? { secondary_key: key } : null, error: null };
            } };
          return { select: () => q };
        }
        if (name === 'atlas_account_links') return { select: () => ({ eq: () => ({ maybeSingle: async () => ({
          data: { account_key: 'E'+'1'.repeat(32), line_user_id: options.linkedLine ?? null }, error:null,
        }) }) }) };
        throw new Error('Unexpected table (storage is faked separately)');
      },
    }),
    getStorageAccess: async (_db: unknown, userId: string) => ({ storageMode: modes[userId] ?? 'none' }),
    Deno: { env: { get: (name: string) => env[name] }, serve: (handler: typeof serve) => { serve = handler; } },
    fetch: fetcher, Date: Clock, Request, Response, URL, URLSearchParams, AbortSignal, structuredClone,
    console: { log: vi.fn(), warn, error: vi.fn() },
  });
  return { calls, lineCalls, mexcCalls, quota, warn, advance: (ms: number) => { now += ms; }, fail: (value: string) => { fail = value; },
    request: (query: string, token: string | null = 'line-token-user-0001', init: RequestInit = {}) => {
      const headers = new Headers(init.headers);
      if (token !== null) headers.set('X-Atlas-Token', token);
      return serve(new Request('https://offline.test/?' + query, { ...init, headers }));
    },
    misCalls: () => calls.filter(url => url.hostname === 'mis.twse.com.tw'),
    yahooSymbols: () => calls
      .filter(url => validation.YAHOO_HOSTS.includes(url.hostname as typeof validation.YAHOO_HOSTS[number]))
      .map(url => decodeURIComponent(url.pathname.split('/').at(-1)!)),
  };
}

describe('private Taiwan realtime negotiation', () => {
  const open = Date.parse('2026-12-08T09:00:00+08:00') / 1000;
  const raw = { chart: { result: [{ meta: { symbol:'2330.TW', currency:'TWD', exchangeTimezoneName:'Asia/Taipei',
    instrumentType:'EQUITY', dataGranularity:'5m', regularMarketTime:open+600,
    currentTradingPeriod:{regular:{start:open,end:open+270*60}} },
    timestamp:[open], indicators:{quote:[{open:[100],high:[100],low:[100],close:[100],volume:[1000]}]} }] } };
  const path = 'symbol=2330.TW&interval=5m&range=1mo';
  const response = (url: URL) => {
    const base = { date:'2026-12-08', symbol:'2330', exchange:'TWSE', market:'TSE', type:'EQUITY' };
    if (url.pathname.includes('/ticker/')) return Response.json({...base, boardLot:1000, tradingCurrency:'TWD', securityType:'01', securityStatus:'NORMAL'});
    return Response.json({...base, timeframe:'5', data:[open,open+600].map(time => ({
      date:new Date(time*1000).toISOString(),open:100,high:100,low:100,close:100,volume:1,
    }))});
  };
  it('checks fresh self grants for both private index routes even after warming the cache', async () => {
    const secondary = {key:USER as string|null};
    const now = open+610;
    const h = harness({now:now*1000,secondary,fugleAdmission:true,
      env:{FUGLE_API_KEY:'offline',FUGLE_SELF_ACCOUNT_GRANTS:'true'},fugleResponse:url=>{
        const id={symbol:'IX0043',exchange:'TPEx',market:'OTC',type:'INDEX',date:'2026-12-08'};
        if (url.pathname.includes('/ticker/')) return Response.json(id);
        if (url.pathname.includes('/quote/')) return Response.json({...id,total:{time:now*1e6,tradeValue:3000000,tradeVolume:30000}});
        const history=url.pathname.includes('/historical/');
        const starts = history ? Array.from({length:25},(_,i)=>open-(25-i)*86400)
          .filter(t=>![0,6].includes(new Date(t*1000).getUTCDay())) : [open];
        return Response.json({...id,timeframe:'5',sort:'asc',data:starts.flatMap(t=>
          Array.from({length:history?55:3},(_,i)=>({date:new Date((t+i*300)*1000).toISOString(),
            open:200,high:200,low:200,close:200,volume:1000000})))});
      }});
    const chart = 'symbol=%5ETWOII&interval=5m&range=1mo&twRealtime=fugle-v1';
    const profile = 'symbol=%5ETWOII&volumeProfile=fugle-index-5m-v1';
    for (const path of [chart,profile]) {
      expect((await h.request(path,null)).status).toBe(401);
      expect((await h.request(path,'line-token-cloud-001')).status).toBe(403);
    }
    expect(h.calls.map(url=>url.href)).toEqual([lineIdToken.LINE_VERIFY_URL,lineIdToken.LINE_VERIFY_URL]);
    const provider = new EdgeYahooProvider('https://offline.test/',{
      access:new MarketProxyAccess(staticTokenSource('line-token-admin-001')),now:()=>now*1000,
      fetcher:(input,init)=>h.request(new URL(String(input)).searchParams.toString(),null,init),
    });
    const signal=new AbortController().signal;
    expect((await provider.getTwChartBars('^TWOII','5m',signal)).realtime).toMatchObject({kind:'fugle'});
    expect((await provider.getTwVolumeEvidence('^TWOII',signal)).evidence).toMatchObject({metric:'turnover',unit:'TWD'});
    for (const path of [chart,profile]) expect((await h.request(path)).status).toBe(200);
    secondary.key=null;
    for (const path of [chart,profile,profile+'&accessOnly=1']) {
      const r=await h.request(path);
      expect(r.status).toBe(403);
      expect(r.headers.get('Cache-Control')).toBe('private, no-store');
      expect(await r.json()).toEqual({status:'unavailable'});
    }
    expect(h.calls.filter(u=>u.hostname==='api.fugle.tw')).toHaveLength(4);
    expect(h.yahooSymbols()).toEqual([]);
    expect(h.warn).not.toHaveBeenCalled();
  });
  it('keeps both linked and unlinked non-admin email accounts on Yahoo with no diagnostics', async () => {
    for (const lineId of [USER, null]) {
      const h = harness({ now:(open+601)*1000, chartResponse:()=>Response.json(raw), linkedLine:lineId,
        fugleResponse:response, fugleAdmission:true, env:{FUGLE_API_KEY:'fixture-only'} });
      const r = await h.request(path+'&twRealtime=fugle-v1',null,{headers:{Authorization:'Bearer verified-test-bearer'}});
      expect((await r.json()).chart.result[0].meta).toEqual({...raw.chart.result[0]!.meta, atlasRealtime:'unavailable'});
      expect(h.calls.filter(u => u.hostname === 'api.fugle.tw')).toHaveLength(0);
    }
  });
  it('authorizes only the exact secondary identity and checks revocation before serving warmed data', async () => {
    const secondary = { key: USER as string | null, missingTable: false };
    const h = harness({ now: (open + 601) * 1000, chartResponse: () => Response.json(raw),
      fugleResponse: response, fugleAdmission: true, secondary, env: { FUGLE_API_KEY: 'fixture-only', FUGLE_SELF_ACCOUNT_GRANTS: 'true' } });
    const q = path + '&twRealtime=fugle-v1';
    const read = async (token: string) => (await (await h.request(q + '&secondaryKey=' + USER, token)).json()).chart.result[0].meta;
    const allowed = await read('line-token-user-0001');
    expect(allowed).toMatchObject({ atlasRealtime: 'fugle', atlasRealtimeVerified: true });
    expect(allowed).not.toHaveProperty('atlasRealtimeCheck');
    expect(await read('line-token-cloud-001')).toMatchObject({ atlasRealtime: 'unavailable' });
    secondary.key = null;
    expect(await read('line-token-user-0001')).toMatchObject({ atlasRealtime: 'unavailable' });
    secondary.missingTable = true;
    expect(await read('line-token-user-0001')).toMatchObject({ atlasRealtime: 'unavailable' });
    expect(await read('line-token-admin-001')).toHaveProperty('atlasRealtimeCheck');
    expect(h.calls.filter(url => url.hostname === 'api.fugle.tw')).toHaveLength(2);
  });
  it('keeps legacy bytes, serves authorized warmed charts privately, never shares them with another signed-in account', async () => {
    const h = harness({ now:(open+601)*1000, chartResponse:()=>Response.json(raw),
      fugleResponse:response, fugleAdmission:true, env:{FUGLE_API_KEY:'fixture-only'} });
    for (const q of [path,path+'&twRealtime=unknown']) expect(await (await h.request(q)).text()).toBe(JSON.stringify(raw));
    expect(h.calls.some(u => u.hostname === 'api.fugle.tw')).toBe(false);
    {
      const r = await h.request(path+'&twRealtime=fugle-v1','line-token-admin-001');
      expect((await r.json()).chart.result[0].meta.atlasRealtime).toBe('fugle');
      expect(r.headers.get('Cache-Control')).toBe('private, max-age=15');
      expect(r.headers.get('Vary')).toContain('Authorization');
    }
    for (const token of ['line-token-user-0001','line-token-cloud-001']) {
      const denied = await h.request(path+'&twRealtime=fugle-v1&isAdmin=true', token);
      expect((await denied.json()).chart.result[0].meta).toEqual({...raw.chart.result[0]!.meta,atlasRealtime:'unavailable'});
      expect(denied.headers.get('Cache-Control')).toBe('private, no-store');
    }
    expect(h.calls.filter(u => u.hostname === 'api.fugle.tw')).toHaveLength(2);
  });
});

describe('dedicated private Taiwan estimator route', () => {
  const q = 'volumeProfile=fugle-5m-v1&symbol=2330.TW';
  it('reaches the stock estimator through the production client, handler, grants and native feed in the same units', async () => {
    const rawCal = JSON.parse(readFileSync(new URL('./fixtures/market-calendar.json', import.meta.url), 'utf8'));
    const calendar = new MarketCalendarStore({ fetcher:async () => Response.json(rawCal) });
    const samples = parseMarketCalendar(rawCal)!.markets.TW.sessions;
    const symbol = '2330.TW', day = '2026-12-08', {open, close} = samples[day];
    let now = open + 3610, closed = false, halted = false;
    await calendar.ensure(now * 1000);
    const bar = (t: number, volume: number) => ({ date:new Date(t * 1000).toISOString(), open:421, high:421, low:421, close:421, volume });
    // Provider slot 54 is the 13:30 closing match (never a 13:25 continuous-trade bucket).
    const normal = (start: number, auctionLots: number) => [
      ...Array.from({length:53}, (_, i) => bar(start + i * 300, 10)), bar(start + 54 * 300, auctionLots),
    ];
    const h = harness({ now:now * 1000, env:{ FUGLE_API_KEY:'offline' }, fugleAdmission:true, fugleResponse: url => {
      const id = {symbol:'2330', exchange:'TWSE', market:'TSE', type:'EQUITY'};
      if (url.pathname.includes('/ticker/')) return Response.json({...id,date:day,securityType:'01',
        securityStatus:halted ? 'SUSPENDED' : 'NORMAL',tradingCurrency:'TWD',boardLot:1000});
      if (url.pathname.includes('/historical/')) {
        const from = url.searchParams.get('from')!, to = url.searchParams.get('to')!;
        return Response.json({...id, timeframe:'5', sort:'asc', data:Object.keys(samples).filter(d => from <= d && d <= to)
          .sort().flatMap(d => normal(samples[d].open,10))});
      }
      return Response.json({...id,date:day,timeframe:'5',data:closed ? normal(open,110) :
        Array.from({length:13}, (_, i) => bar(open+i*300,i === 12 ? 9_999 : 10))});
    } });
    const provider = new EdgeYahooProvider('https://offline.test/', {
      access:new MarketProxyAccess(staticTokenSource('line-token-admin-001')), now:() => now * 1000,
      fetcher:(input, init) => h.request(new URL(String(input)).searchParams.toString(),null,init),
    });
    const evaluate = async () => {
      const { evidence, tradingHalted } = await provider.getTwVolumeEvidence(symbol,new AbortController().signal);
      return forecastVolume({ day, symbol, now, evidence, calendar, haltedOrLocked:tradingHalted });
    };
    const early = await evaluate();
    expect(early).toMatchObject({status:'ok',timeKey:'10:00',source:'fugle-regular-lots',currentCumVolume:120_000,
      validHistoryDays:20, refDate:'2026-12-07',refFullDayVolume:540_000,vsRefSameTimeRatio:1,rvol20SameTime:1});
    expect(early.estimatedFullDayVolume).toBeCloseTo(540_000,5);
    expect(early.vsRefChangePct).toBeCloseTo(0,8);
    halted = true;
    h.advance(121_000); now+=121;
    expect(await evaluate()).toMatchObject({ status:'trading_halted_or_locked', estimatedFullDayVolume:null,
      refDate:'2026-12-07', vsRefChangePct:null });
    halted = false;
    h.advance(61_000); now+=61;
    expect(await evaluate()).toMatchObject({ status:'ok', timeKey:'10:00', currentCumVolume:120_000 });
    closed = true;
    h.advance((close+180-now)*1000); now=close+180;
    const final = await evaluate();
    expect(final).toMatchObject({status:'post_close',timeKey:'13:30',currentCumVolume:640_000,estimatedFullDayVolume:640_000});
    expect(final.vsRefChangePct).toBeCloseTo((640_000/540_000-1)*100,8);
    expect(h.yahooSymbols()).toEqual([]);
    const native = h.calls.filter(u => u.hostname === 'api.fugle.tw');
    expect(native.filter(u => u.pathname.includes('/ticker/'))).toHaveLength(4);
    expect(native.filter(u => u.pathname.includes('/intraday/candles/'))).toHaveLength(3); // None while halted.
    expect(native.filter(u => u.pathname.includes('/historical/'))).toHaveLength(1); // No second history or daily total.
    expect(native).toHaveLength(8);
  });
  it('can recheck a qualified chart access without any upstream credentials or calls; a revoked grant stops working', async () => {
    const secondary = { key: USER as string | null };
    const h = harness({ env:{ FUGLE_SELF_ACCOUNT_GRANTS:'true' }, secondary });
    const probe = q + '&accessOnly=1';
    expect((await h.request(probe,null)).status).toBe(401);
    const allowed = await h.request(probe,'line-token-user-0001');
    expect(allowed.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await allowed.json()).toEqual({ version:1, symbol:'2330.TW', authorized:true });
    secondary.key = null;
    const revoked = await h.request(probe,'line-token-user-0001');
    expect(revoked.status).toBe(403);
    expect(await revoked.json()).toEqual({ status:'unavailable' });
    expect(h.lineCalls.filter(t => t === 'line-token-user-0001')).toHaveLength(2);
    expect(h.calls.some(u => u.hostname === 'api.fugle.tw')).toBe(false);
    expect(h.yahooSymbols()).toEqual([]);
  });
  it.each(['database error', 'aborted lookup', 'malformed response'] as const)(
    'reports %s as retryable for estimate and access-only, not as a revoked grant', async why => {
      const lookup = vi.fn(() => {
        if (why === 'aborted lookup') throw new DOMException('offline grant detail', 'AbortError');
        if (why === 'database error') return { data:null, error:{ code:'42P01', detail:'offline grant detail' } };
        return { data:[{ secondary_key:USER }], error:null };
      });
      const secondary = { key: USER, lookup };
      const h = harness({ env:{ FUGLE_API_KEY:'test-only', FUGLE_SELF_ACCOUNT_GRANTS:'true' }, fugleAdmission:true, secondary });
      const probe = q + '&accessOnly=1';
      for (const query of [q, probe]) {
        const r = await h.request(query,'line-token-user-0001');
        expect(r.status).toBe(503);
        expect(r.headers.get('Retry-After')).toBe('60');
        expect(r.headers.get('Cache-Control')).toBe('private, no-store');
        expect(r.headers.get('Vary')).toBe('X-Atlas-Token, Authorization, Origin');
        expect(await r.json()).toEqual({ status:'unavailable' });
      }
      const owner = await h.request(probe,'line-token-admin-001');
      expect(owner.status).toBe(200);
      expect(await owner.json()).toEqual({ version:1, symbol:'2330.TW', authorized:true });
      const disabled = harness({ secondary });
      expect((await disabled.request(probe,'line-token-user-0001')).status).toBe(403);
      expect(lookup).toHaveBeenCalledTimes(2);
      expect(h.calls.some(u => u.hostname === 'api.fugle.tw')).toBe(false);
      expect(h.yahooSymbols()).toEqual([]);
    },
  );
  it('freshly verifies the owner/grant even on a warmed read; no ordinary Yahoo, daily data, or other personal allowlists', async () => {
    const secondary = { key: USER as string | null };
    const open = Date.parse('2026-12-08T01:00:00Z') / 1000;
    const h = harness({ now: (open + 910) * 1000, env: { FUGLE_API_KEY:'offline', FUGLE_SELF_ACCOUNT_GRANTS:'true' },
      fugleAdmission:true, secondary, fugleResponse: url => {
        const ref = { symbol:'2330', exchange:'TWSE', market:'TSE', type:'EQUITY' };
        if (url.pathname.includes('/ticker/')) return Response.json({ ...ref, date:'2026-12-08', securityType:'01',
          securityStatus:'NORMAL', tradingCurrency:'TWD', boardLot:1000 });
        const history = url.pathname.includes('/historical/');
        return Response.json({ ...ref, timeframe:'5', ...(history ? {sort:'asc'} : {date:'2026-12-08'}),
          data:[0,300,600,900].map(s => ({ date:new Date((open + s - (history ? 86400 : 0))*1000).toISOString(),
            open:40, high:40, low:40, close:40, volume:3 })) });
      },
    });
    expect((await h.request(q, null)).status).toBe(401);
    expect((await h.request(q + '&isAdmin=true','line-token-cloud-001')).status).toBe(403);
    expect(h.calls.some(u => u.hostname === 'api.fugle.tw')).toBe(false);
    const owner = await h.request(q,'line-token-admin-001');
    expect(owner.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await owner.json()).toMatchObject({ source:'fugle-tw-regular-lot-5m', completedThrough:open+900 });
    const secondaryRead = await h.request(q,'line-token-user-0001');
    expect(secondaryRead.status).toBe(200);
    secondary.key = null;
    const denied = await h.request(q,'line-token-user-0001');
    expect(denied.status).toBe(403); expect(await denied.json()).toEqual({status:'unavailable'});
    expect(h.lineCalls.filter(t => t === 'line-token-user-0001')).toHaveLength(2);
    expect(h.calls.filter(u => u.hostname === 'api.fugle.tw')).toHaveLength(3);
    expect(h.yahooSymbols()).toEqual([]);
    expect((await h.request(q + '&listedFlow=2330.TW','line-token-admin-001')).status).toBe(400);
  });
});

describe('market-chart warrant book endpoint', () => {
  const close = Date.parse('2026-11-26T13:30:00+08:00');
  const row = { d: '20261126', t: '13:30:00', tlong: String(close), ex: 'tse', rch: '2454' };
  const captured = [
    { ...row, c: '066186', b: '0.6800_', g: '10_', a: '0.6900_', f: '10_' },
    { ...row, c: '04917T', b: '2.0700_', g: '10_', a: '-', f: '-', z: '-', v: '0' },
    { ...row, c: '714060', ex: 'otc', b: '0.4500_', g: '10_', a: '0.7000_', f: '10_', trade: { t: '09:23:39', z: '0.4400' } },
  ];

  it('uses the shared gate for login and quota before touching MIS', async () => {
    const h = harness({ now: close, warrants: captured, limits: { user: { window: 1, daily: 5 }, cloud: { window: 3, daily: 5 }, siteDaily: 10 } });
    const path = 'warrantQuotes=066186.TW';
    expect(await (await h.request(path, null)).json()).toMatchObject({ ok: false, code: 'LOGIN_REQUIRED' });
    expect(h.misCalls()).toHaveLength(0);
    expect((await h.request(path)).status).toBe(200);
    const limited = await h.request(path);
    expect(limited.status).toBe(429);
    expect(limited.headers.get('Retry-After')).toBe('120');
    expect(await limited.json()).toMatchObject({ ok: false, code: 'USER_WINDOW' });
    expect(h.misCalls()).toHaveLength(1);
  });

  it('validates warrant symbols and uses 20 by default with an explicit hard cap of 40', async () => {
    const h = harness({ now: close, warrants: [] });
    const codes = Array.from({ length: 41 }, (_, i) => `06${String(i).padStart(4, '0')}.TW`);
    for (const path of [
      'warrantQuotes=2330.TW', 'warrantQuotes=066186.TW&quotes=AAPL', 'warrantQuotes=066186.TW&limit=41',
      `warrantQuotes=${codes.slice(0, 21).join(',')}`, `warrantQuotes=${codes.join(',')}&limit=40`,
    ]) expect((await h.request(path)).status, path).toBe(400);
    expect(h.misCalls()).toHaveLength(0);
    const response = await h.request(`warrantQuotes=${codes.slice(0, 40).join(',')}&limit=40`);
    expect(response.status).toBe(200);
    expect(Object.keys((await response.json()).results)).toHaveLength(40);
    expect(h.misCalls().map(call => call.searchParams.get('ex_ch')!.split('|').length)).toEqual([20, 20]);
  });

  it('uses the actual book timestamp and labels the recorded after-close snapshot as closed', async () => {
    const h = harness({ now: close + 41 * 60_000, warrants: captured });
    const response = await h.request('warrantQuotes=066186.tw,04917t.tw,714060.TWO,066186.TW');
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await response.json()).toEqual({
      asOf: close / 1000 + 41 * 60, session: 'closed', source: 'twse-mis',
      results: {
        '066186.TW': { status: 'available', bid: 0.68, bidSize: 10, ask: 0.69, askSize: 10, quoteTime: close / 1000 },
        '04917T.TW': { status: 'available', bid: 2.07, bidSize: 10, ask: null, askSize: null, quoteTime: close / 1000 },
        '714060.TWO': { status: 'available', bid: 0.45, bidSize: 10, ask: 0.7, askSize: 10, quoteTime: close / 1000 },
      },
    });
    expect(h.misCalls()[0]!.searchParams.get('ex_ch')).toBe('tse_066186.tw|tse_04917T.tw|otc_714060.tw');
    expect(h.calls.every(call => call.hostname === 'mis.twse.com.tw' || call.href === lineIdToken.LINE_VERIFY_URL)).toBe(true);
  });

  it('separates ask-only, no book, mismatched venue, malformed time and stale quotes', async () => {
    const h = harness({ now: close + 1000, warrants: [
      { ...row, c: '066186', a: '-_0.6900_', f: '0_18_', b: '-' },
      { ...row, c: '066187', a: '-_', b: '-' },
      { ...row, c: '066188', ex: 'otc', a: '1.10' },
      { ...row, c: '066189', t: '13:29:00', a: '1.10' },
      { ...row, c: '066190', d: '20261125', tlong: String(close - 86400000), a: '1.10' },
      { ...row, c: '009999', rch: undefined, a: '1.10' },
    ] });
    const body = await (await h.request('warrantQuotes=066186.TW,066187.TW,066188.TW,066189.TW,066190.TW,009999.TW')).json();
    expect(body.results['066186.TW']).toMatchObject({ status: 'available', bid: null, ask: 0.69, askSize: 18 });
    expect(body.results['066187.TW']).toMatchObject({ status: 'no_book', bid: null, ask: null });
    expect(body.results['066188.TW']).toMatchObject({ status: 'no_quote', quoteTime: null });
    expect(body.results['066189.TW']).toMatchObject({ status: 'no_quote', quoteTime: null });
    expect(body.results['066190.TW']).toMatchObject({ status: 'stale', quoteTime: close / 1000 - 86400, bid: null, ask: null });
    expect(body.results['009999.TW']).toMatchObject({ status: 'no_quote', quoteTime: null });
  });

  it('ages regular-session records out even within the shared adapter cache', async () => {
    const bookTime = close - 10 * 60_000;
    const h = harness({ now: bookTime + 59_000, warrants: [{ ...row, c: '066186', t: '13:20:00', tlong: String(bookTime), a: '1.10' }] });
    const path = 'warrantQuotes=066186.TW';
    expect(await (await h.request(path)).json()).toMatchObject({ session: 'regular', results: { '066186.TW': { status: 'available', ask: 1.1 } } });
    h.advance(2000);
    expect(await (await h.request(path)).json()).toMatchObject({ session: 'regular', results: { '066186.TW': { status: 'stale', ask: null } } });
    expect(h.misCalls()).toHaveLength(1);
  });

  it.each(['network', 'timeout', 'http', 'json', 'shape', 'api'])('returns source_unavailable on MIS %s', async (fail) => {
    const h = harness({ now: close, fail });
    expect(await (await h.request('warrantQuotes=066186.TW')).json()).toMatchObject({ results: {
      '066186.TW': { status: 'source_unavailable', bid: null, ask: null, quoteTime: null },
    } });
  });
});

describe('market-chart endpoint MIS integration (all upstreams are fake)', () => {
  it('serves official exact-day TPEx OHLC after close when neither Yahoo nor MIS has the OTC close', async () => {
    const now = Date.parse('2026-12-16T13:35:00+08:00');
    const h = harness({ now, fail: 'http', tpexResponse: () => Response.json({ aaData: [
      ['115/12/15', '283.50', '284.50', '279.00', '280.77'],
      ['115/12/16', '279.00', '287.25', '278.50', '286.55'],
    ] }) });
    const result = await (await h.request('quotes=%5ETWOII')).json();
    expect(result).toMatchObject({ errors: {}, results: { '^TWOII': { atlasTpexIndexDaily: [
      { day: '2026-12-15', close: 280.77 },
      { day: '2026-12-16', open: 279, high: 287.25, low: 278.5, close: 286.55 },
    ] } } });
    expect(h.yahooSymbols()).toEqual([]);
  });

  it('uses one MIS batch for mixed TW/US requests and supplies the otherwise absent OTC index', async () => {
    const h = harness(), response = await h.request('quotes=^TWII,2330.TW,^TWOII,6488.TWO,AAPL');
    expect(response.status).toBe(200);
    const { results, errors } = await response.json();
    expect(errors).toEqual({}); expect(h.misCalls()).toHaveLength(1);
    expect(h.misCalls()[0]!.searchParams.get('ex_ch')).toBe('tse_t00.tw|tse_2330.tw|otc_o00.tw|otc_6488.tw');
    expect(results['^TWII'].chart.result[0].meta).toMatchObject({ atlasLiveSource: 'twse-mis', regularMarketPrice: 42306.23 });
    expect(results['^TWOII'].chart.result[0].timestamp).toEqual([MIS_TODAY]);
    expect(results['^TWOII'].chart.result[0].meta.atlasLiveSource).toBe('twse-mis');
    expect([...new Set(h.yahooSymbols())].sort()).toEqual(['2330.TW', '6488.TWO', 'AAPL', '^TWII'].sort());
    expect(h.warn).not.toHaveBeenCalled();
    expect(results['6488.TWO'].chart.result[0].indicators.quote[0].volume.at(-1)).toBe(100000);
    expect(results['2330.TW'].chart.result[0].indicators.quote[0].close.at(-1)).toBeNull();
    expect(results.AAPL).toEqual(validation.slimChartPayload(misYahoo('AAPL', true)));
    await h.request('quotes=^TWII,6488.TWO'); expect(h.misCalls()).toHaveLength(1);
  });
  it.each(['http', 'stale', 'absent'])('does not fall back to Yahoo or emit a failure for unavailable OTC MIS (%s)', async (fail) => {
    const h = fail === 'absent' ? harness({ warrants: [] }) : harness({ fail });
    const response = await h.request('quotes=%5Etwoii');
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ results: {}, errors: {} });
    expect(h.misCalls()[0]!.searchParams.get('ex_ch')).toBe('otc_o00.tw');
    expect(h.yahooSymbols()).toEqual([]);
    expect(h.warn).not.toHaveBeenCalled();
  });
  it.each([
    '2026-11-05T00:59:59Z', // before market open
    '2026-11-07T01:47:00Z', // weekend
  ])('has no upstream request or synthetic OTC quote before opening or on weekends: %s', async (date) => {
    const h = harness({ now: Date.parse(date) });
    expect(await (await h.request('quotes=%5ETWOII')).json()).toMatchObject({ results: {}, errors: {} });
    expect(h.misCalls()).toEqual([]);
    expect(h.yahooSymbols()).toEqual([]);
    expect(h.warn).not.toHaveBeenCalled();
  });
  it('after hours rejects intraday prints and admits only an exact OTC closing print', async () => {
    const now = Date.parse('2026-11-05T05:30:01Z');
    const out = harness({ now });
    expect(await (await out.request('quotes=%5ETWOII')).json()).toMatchObject({ results: {}, errors: {} });
    expect(out.misCalls()[0]!.searchParams.get('ex_ch')).toBe('otc_o00.tw');
    expect(out.yahooSymbols()).toEqual([]);
    expect(out.warn).not.toHaveBeenCalled();
    const close = harness({ now, warrants: misRows().map(row => ({ ...row, t: '13:30:00' })) });
    const { results } = await (await close.request('quotes=%5ETWOII,2330.TW')).json();
    expect(results['^TWOII'].chart.result[0].meta).toMatchObject({
      atlasLiveSource: 'twse-mis', regularMarketTime: Math.floor(now / 1000) - 1, regularMarketPrice: 329.65,
    });
    expect(close.misCalls()[0]!.searchParams.get('ex_ch')).toBe('otc_o00.tw');
    expect(close.yahooSymbols()).toEqual(['2330.TW']);
  });
  it('requests only an opted-in stock after close, accepts a real auction and preserves its time and OHLC', async () => {
    const now = Date.parse('2026-12-28T13:46:00+08:00');
    const row = {c:'2382',ex:'tse',d:'20261228',t:'13:30:00',z:'-',trade:{t:'13:30:00',z:'295.5'},o:'290.5',h:'295.5',l:'284.5',v:'300',y:'296'};
    const request = 'quotes=2382.TW,2330.TW&twClose=2382.TW,9999.TW';
    const h = harness({now, warrants:[row]});
    const result = (await (await h.request(request)).json()).results['2382.TW'].chart.result[0];
    expect(h.misCalls()[0]!.searchParams.get('ex_ch')).toBe('tse_2382.tw');
    expect(result.meta).toMatchObject({atlasLiveSource:'twse-mis',regularMarketPrice:295.5,regularMarketTime:Date.parse('2026-12-28T13:30:00+08:00')/1000});
    expect(result.indicators.quote[0].close.at(-1)).toBe(295.5);
    expect(result.indicators.quote[0].high.at(-1)).toBe(295.5);
    await h.request(request);
    expect(h.misCalls()).toHaveLength(1);
    const carried = harness({now, warrants:[{...row,trade:{t:'13:12:00',z:'286'}}]});
    expect((await (await carried.request(request)).json()).results['2382.TW'].chart.result[0].meta.atlasLiveSource).toBeUndefined();
    const expired = harness({now:Date.parse('2026-12-28T14:30:00+08:00'),warrants:[row]});
    await expired.request(request);
    expect(expired.misCalls()).toHaveLength(0);
  });
  it.each([false, true])('does not classify OTC as Yahoo rate-limited in a mixed batch (MIS fails: %s)', async (misFails) => {
    // ^TWOII is beyond the initial six workers, where a prior Yahoo 429 otherwise
    // marks unstarted quotes rate_limited instead of calling Yahoo for them.
    const h = harness({ yahooStatus: { AAPL: 429 }, fail: misFails ? 'http' : undefined });
    const { results, errors } = await (await h.request('quotes=AAPL,AMZN,GOOG,META,MSFT,NVDA,AMD,QQQ,SPY,TSLA,^TWOII')).json();
    expect(errors.AAPL).toBe('rate_limited');
    expect(errors).not.toHaveProperty('^TWOII');
    expect(h.yahooSymbols()).not.toContain('^TWOII');
    if (misFails) expect(results).not.toHaveProperty('^TWOII');
    else expect(results['^TWOII'].chart.result[0].timestamp).toEqual([MIS_TODAY]);
    expect(h.warn).toHaveBeenCalledTimes(1);
    expect(h.warn.mock.calls[0]![0]).not.toContain('^TWOII');
  });
  it.each(['^TWII', '6488.TWO'])('overlays a daily chart request for %s with a short HTTP cache', async (symbol) => {
    const h = harness(), response = await h.request(`symbol=${encodeURIComponent(symbol)}&interval=1d&range=5y`);
    expect(response.status).toBe(200); expect(response.headers.get('Cache-Control')).toBe('private, max-age=15');
    const raw = await response.json();
    expect(raw.chart.result[0].timestamp.at(-1)).toBe(MIS_TODAY);
    expect(raw.chart.result[0].meta.atlasLiveSource).toBe('twse-mis'); expect(h.misCalls()).toHaveLength(1);
  });
  it.each(['network', 'timeout', 'http', 'json', 'shape', 'stale', 'api'])('keeps the full Yahoo payload after MIS %s', async (fail) => {
    const h = harness({ fail }), response = await h.request('symbol=%5ETWII&interval=1d&range=5y');
    expect(response.status).toBe(200); expect(await response.json()).toEqual(misYahoo('^TWII', true));
  });
  it('keeps a failed Yahoo history an error in chart mode instead of a lone MIS bar', async () => {
    const h = harness(), response = await h.request('symbol=%5ETWOII&interval=1d&range=5y');
    expect(response.status).toBe(404); expect((await response.json()).error).toBeDefined();
  });
  it('preserves #224 5m hole filling when MIS is unavailable', async () => {
    const h = harness({ fail: 'network', fill: true }), response = await h.request('symbol=%5ETWII&interval=1d&range=5y');
    const raw = await response.json();
    expect(raw.chart.result[0].meta.atlasIntradayFill).toContain('2026-11-04');
    expect(raw.chart.result[0].indicators.quote[0].close[1]).toBe(42948.91);
    expect(raw.chart.result[0].meta.atlasLiveSource).toBeUndefined();
    expect(h.calls.filter(url => url.searchParams.get('interval') === '5m')).toHaveLength(1);
  });
  it('holds a missed MIS print briefly, then restores the uncached Yahoo source', async () => {
    const h = harness();
    expect((await (await h.request('quotes=^TWII')).json()).results['^TWII'].chart.result[0].meta.atlasLiveSource).toBe('twse-mis');
    h.advance(21_000); h.fail('http');
    const held = (await (await h.request('quotes=^TWII')).json()).results['^TWII'].chart.result[0].meta;
    // One missed answer keeps the exchange price with the time it was really traded.
    expect(held).toMatchObject({ atlasLiveSource: 'twse-mis', regularMarketPrice: 42306.23, regularMarketTime: MIS_NOW / 1000 - 25 });
    h.advance(180_000);
    const next = await (await h.request('quotes=^TWII')).json();
    expect(next.results['^TWII']).toEqual(validation.slimChartPayload(misYahoo('^TWII', true)));
  });
  it.each(['2026-11-05T05:30:01Z', '2026-11-07T01:47:00Z'])('never calls MIS after the close or on a weekend: %s', async (date) => {
    const h = harness({ now: Date.parse(date) });
    const response = await h.request('symbol=2330.TW&interval=1d&range=5y');
    expect(await response.json()).toEqual(misYahoo('2330.TW', true)); expect(h.misCalls()).toHaveLength(0);
    expect(response.headers.get('Cache-Control')).toBe('private, max-age=600');
  });
  it('annotates a contradictory TW 5m bar without a private 1m lookup or public 1m access', async () => {
    const now = Date.parse('2026-12-07T12:28:00+08:00');
    const h = harness({ now, chartResponse(symbol, url) {
      const raw = misYahoo(symbol, true), r = raw.chart.result[0], minute = url.searchParams.get('interval') === '1m';
      Object.assign(r.meta, { dataGranularity: minute ? '1m' : '5m', regularMarketTime: now/1000, regularMarketVolume: 7_401_000 });
      r.timestamp = Array.from({length:minute ? 5 : 1}, (_,i)=>Date.parse('2026-12-07T12:10:00+08:00')/1000+i*60);
      for (const key of ['open','high','low','close'] as const) r.indicators.quote[0][key] = r.timestamp.map(()=>100);
      r.indicators.quote[0].volume = minute ? [1,2,3,4,5] : [7_808_089];
      return Response.json(raw);
    }});
    const res=await h.request('symbol=2454.TW&interval=5m&range=1mo&twVolume=v1');
    expect(res.status).toBe(200);
    const result=(await res.json()).chart.result[0];
    expect(result.indicators.quote[0].volume).toEqual([7_808_089]);
    expect(result.meta.atlasFiveMinuteVolumeConflicts[0].suspectAt).toBe(result.timestamp[0]);
    expect(h.calls.filter(call=>call.searchParams.get('interval')==='1m')).toHaveLength(0);
    expect((await h.request('symbol=2454.TW&interval=1m&range=5d')).status).toBe(400);
  });
  it('negotiates TW 5m volume across independent Pages/Edge deployments without changing the legacy wire response', async () => {
    const now = Date.parse('2026-12-07T12:28:00+08:00'), symbol = '2454.TW';
    const raw = misYahoo(symbol), row = raw.chart.result[0]!, native = [41_645, 7_808_089, 93_836];
    Object.assign(row.meta, { dataGranularity: '5m', regularMarketTime: now / 1000, regularMarketVolume: 7_401_000 });
    row.timestamp = native.map((_, i) => now / 1000 - (23 - i * 5) * 60);
    for (const field of ['open', 'high', 'low', 'close'] as const) row.indicators.quote[0]![field] = native.map(() => 100);
    row.indicators.quote[0]!.volume = native;
    const bytes = JSON.stringify(raw), h = harness({ now, chartResponse: (_, url) =>
      url.searchParams.get('interval') === '5m' ? new Response(bytes) : new Response('', { status: 404 }) });
    const legacy = 'symbol=2454.TW&interval=5m&range=1mo&events=0';
    // Old Pages against old/new Edge: the unchanged upstream bytes guarantee old
    // normalizers keep exactly their native volumes, not mandatory null -> zero.
    for (const path of [legacy, legacy + '&twVolume=v2']) {
      expect(await (await h.request(path)).text()).toBe(bytes);
    }
    expect(h.calls.filter(u => validation.YAHOO_HOSTS.some(host => host === u.hostname))
      .map(u => u.searchParams.get('interval'))).toEqual(['5m', '5m']);
    const session = new MarketProxyAccess(staticTokenSource('line-token-user-0001'));
    for (const edge of ['old', 'new'] as const) {
      const fetcher: typeof fetch = async input => {
        const url = new URL(String(input));
        expect(url.searchParams.get('twVolume')).toBe('v1');
        if (edge === 'new') return h.request(url.search.slice(1));
        // The existing unmodified validateChartRequest ignores unknown query keys.
        expect(validation.validateChartRequest(url.searchParams)).toEqual(validation.validateChartRequest(new URLSearchParams(legacy)));
        return new Response(bytes);
      };
      const reader = new EdgeYahooProvider('https://offline.test/', { now: () => now, fetcher, access: session });
      const bars = await reader.getBars(symbol, '5m');
      expect(bars.bars.map(b => b.close)).toEqual([100, 100, 100]);
      expect(coloredVolume(bars.bars).map(point => point.value)).toEqual(native);
      expect(bars.missingVolumeAt).toBeUndefined();
      expect(bars.bars.filter(b => b.volumeSuspect).map(b => b.time)).toEqual(edge === 'new' ? [row.timestamp[1]] : []);
    }
    // A legacy tab opened *after* a new one also sees the original bytes.
    expect(await (await h.request(legacy)).text()).toBe(bytes);
    expect(h.calls.filter(u => u.searchParams.get('interval') === '1m')).toHaveLength(0);
    expect(h.calls.some(u => u.searchParams.has('twVolume'))).toBe(false);
  });

  it('leaves US and intraday requests unchanged', async () => {
    const h = harness();
    for (const query of ['symbol=AAPL&interval=1d&range=5y', 'symbol=2330.TW&interval=5m&range=5d']) {
      const response = await h.request(query);
      expect(response.status).toBe(200);
      expect((await response.json()).chart.result[0].meta.atlasLiveSource).toBeUndefined();
    }
    expect(h.misCalls()).toHaveLength(0);
  });
});

describe('market-chart prepost=1 (live US extended quotes)', () => {
  const yahooCalls = (h: ReturnType<typeof harness>) => h.calls.filter(url => validation.YAHOO_HOSTS.includes(url.hostname as never));

  it('asks Yahoo for pre/post bars on 1m and 1d only, with a 20-second private cache', async () => {
    const h = harness();
    const minute = await h.request('symbol=AAPL&interval=1m&range=1d&prepost=1&events=0');
    expect(minute.status).toBe(200);
    expect(minute.headers.get('Cache-Control')).toBe('private, max-age=20');
    expect(minute.headers.get('Vary')).toBe('X-Atlas-Token, Origin');
    expect(yahooCalls(h).at(-1)!.searchParams.get('includePrePost')).toBe('true');
    expect(yahooCalls(h).at(-1)!.searchParams.get('interval')).toBe('1m');
    const daily = await h.request('symbol=AAPL&interval=1d&range=1mo&prepost=1');
    expect(daily.status).toBe(200);
    expect(daily.headers.get('Cache-Control')).toBe('private, max-age=20');
    expect(yahooCalls(h).filter(url => url.searchParams.get('interval') === '1d').at(-1)!.searchParams.get('includePrePost')).toBe('true');
    // Each request passes the same sign-in and quota gate as any chart.
    expect(h.quota.rpcCalls).toHaveLength(2);
  });

  it('ignores prepost on other intervals and keeps 1m closed without it', async () => {
    const h = harness();
    const intraday = await h.request('symbol=AAPL&interval=5m&range=1mo&prepost=1');
    expect(intraday.status).toBe(200);
    expect(intraday.headers.get('Cache-Control')).toBe('private, max-age=60');
    expect(yahooCalls(h).every(url => url.searchParams.get('includePrePost') === 'false')).toBe(true);
    const before = yahooCalls(h).length;
    expect((await h.request('symbol=AAPL&interval=1m&range=1d')).status).toBe(400);
    expect((await h.request('symbol=2330.TW&interval=1m&range=1d&prepost=1')).status).toBe(400);
    expect(yahooCalls(h)).toHaveLength(before);
  });

  it('still requires sign-in and an allowed origin before contacting Yahoo', async () => {
    const h = harness();
    expect((await h.request('symbol=AAPL&interval=1m&range=1d&prepost=1', null)).status).toBe(401);
    const foreign = await h.request('symbol=AAPL&interval=1m&range=1d&prepost=1', 'line-token-user-0001', { headers: { Origin: 'https://example.com' } });
    expect(foreign.status).toBe(403);
    expect(yahooCalls(h)).toHaveLength(0);
  });
});

describe('market-chart sign-in and usage quota (LINE, device sessions and the quota RPC are fake)', () => {
  const small = (overrides: Partial<QuotaLimits> = {}): QuotaLimits => ({ user: { window: 1000, daily: 1000 }, cloud: { window: 1000, daily: 1000 }, siteDaily: 1000, ...overrides });
  const QUERY = 'symbol=AAPL&interval=1d&range=5y';

  it('answers 401 LOGIN_REQUIRED without a token, also for callers without an Origin, before any upstream call', async () => {
    const h = harness(), response = await h.request(QUERY, null);
    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ ok: false, code: 'LOGIN_REQUIRED', error: '登入 LINE 後可查看即時行情與更多股票。' });
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(h.calls).toHaveLength(0); expect(h.quota.rpcCalls).toHaveLength(0);
  });

  it('answers 401 for a token LINE rejects and for a malformed token', async () => {
    const h = harness();
    const rejected = await h.request(QUERY, 'line-token-unknown-1');
    expect(rejected.status).toBe(401); expect((await rejected.json()).code).toBe('LOGIN_REQUIRED');
    expect(h.lineCalls).toEqual(['line-token-unknown-1']);
    expect((await h.request(QUERY, 'short')).status).toBe(401);
    expect((await h.request(QUERY, 'atlasdev.not-a-valid-device-token')).status).toBe(401);
    expect(h.lineCalls).toHaveLength(1);
    expect(h.calls.filter(url => validation.YAHOO_HOSTS.includes(url.hostname as never))).toHaveLength(0);
  });

  it('serves a signed-in user with private caching and verifies the token with LINE once per 5 minutes', async () => {
    const h = harness();
    const first = await h.request(QUERY);
    expect(first.status).toBe(200);
    expect(first.headers.get('Cache-Control')).toBe('private, max-age=600');
    expect(first.headers.get('Vary')).toBe('X-Atlas-Token, Origin');
    const quotes = await h.request('quotes=AAPL');
    expect(quotes.status).toBe(200); expect(quotes.headers.get('Cache-Control')).toBe('private, max-age=20');
    expect(h.lineCalls).toHaveLength(1);
    expect(h.quota.rpcCalls).toHaveLength(2);
    expect(h.quota.rpcCalls[0]).toEqual({ user_id: USER, window_limit: 200, daily_limit: 3000, site_limit: 50000, site_exempt: false });
  });

  it('accepts a remembered-device token and applies the signed-in limits', async () => {
    const h = harness();
    expect((await h.request(QUERY, DEVICE_TOKEN)).status).toBe(200);
    expect(h.lineCalls).toHaveLength(0);
    expect(h.quota.rpcCalls[0]).toMatchObject({ user_id: DEVICE, window_limit: 200, daily_limit: 3000, site_exempt: false });
  });

  it('uses the cloud limits for cloud-authorised users', async () => {
    const h = harness();
    expect((await h.request(QUERY, 'line-token-cloud-001')).status).toBe(200);
    expect(h.quota.rpcCalls[0]).toEqual({ user_id: CLOUD, window_limit: 600, daily_limit: 15000, site_limit: 50000, site_exempt: true });
  });

  it('answers 429 USER_WINDOW with Retry-After once the 10-minute cap is used', async () => {
    const h = harness({ limits: small({ user: { window: 2, daily: 1000 } }) });
    expect((await h.request(QUERY)).status).toBe(200);
    expect((await h.request(QUERY)).status).toBe(200);
    const refused = await h.request(QUERY);
    expect(refused.status).toBe(429);
    expect(refused.headers.get('Retry-After')).toBe('120');
    expect(refused.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await refused.json()).toEqual({ ok: false, code: 'USER_WINDOW', error: '查詢太頻繁，請稍後再試（每 10 分鐘上限）', retryAfterSeconds: 120 });
  });

  it('answers 429 USER_DAILY once the daily cap is used', async () => {
    const h = harness({ limits: small({ user: { window: 1000, daily: 1 } }) });
    expect((await h.request(QUERY)).status).toBe(200);
    const refused = await h.request(QUERY);
    expect(refused.status).toBe(429); expect(refused.headers.get('Retry-After')).toBe('3600');
    expect(await refused.json()).toEqual({ ok: false, code: 'USER_DAILY', error: '今日免費額度已用完，明天再試', retryAfterSeconds: 3600 });
  });

  it('never counts or refuses the admin', async () => {
    const h = harness({ limits: small({ user: { window: 1, daily: 1 }, cloud: { window: 1, daily: 1 }, siteDaily: 1 }) });
    for (let i = 0; i < 5; i++) expect((await h.request(QUERY, 'line-token-admin-001')).status).toBe(200);
    expect(h.quota.rpcCalls).toHaveLength(0);
  });

  it('after the site cap refuses ordinary users with SITE_DAILY but still serves cloud users and the admin', async () => {
    const h = harness({ limits: small({ siteDaily: 2 }) });
    expect((await h.request(QUERY)).status).toBe(200);
    expect((await h.request(QUERY, DEVICE_TOKEN)).status).toBe(200);
    const refused = await h.request(QUERY);
    expect(refused.status).toBe(429);
    expect(await refused.json()).toEqual({ ok: false, code: 'SITE_DAILY', error: '今日免費額度已用完，明天再試', retryAfterSeconds: 3600 });
    expect((await h.request(QUERY, DEVICE_TOKEN)).status).toBe(429);
    expect((await h.request(QUERY, 'line-token-cloud-001')).status).toBe(200);
    expect((await h.request(QUERY, 'line-token-admin-001')).status).toBe(200);
  });

  it('fails closed with 503 for ordinary users when the quota RPC fails, without crashing', async () => {
    const h = harness();
    h.quota.fail(true);
    const response = await h.request(QUERY);
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ ok: false, code: 'QUOTA_UNAVAILABLE' });
    expect((await h.request(QUERY, 'line-token-cloud-001')).status).toBe(200);
    expect((await h.request(QUERY, 'line-token-admin-001')).status).toBe(200);
    h.quota.fail(false);
    expect((await h.request(QUERY)).status).toBe(200);
  });

  it('answers 503 when the server configuration is incomplete', async () => {
    const response = await harness({ env: { SUPABASE_SERVICE_ROLE_KEY: '' } }).request(QUERY);
    expect(response.status).toBe(503); expect((await response.json()).code).toBe('AUTH_UNAVAILABLE');
  });

  it('answers the preflight without a token, allowing X-Atlas-Token for a day', async () => {
    const h = harness();
    const response = await h.request(QUERY, null, { method: 'OPTIONS', headers: { Origin: 'https://wudn9922.github.io', 'Access-Control-Request-Headers': 'x-atlas-token' } });
    expect(response.status).toBe(204);
    expect(response.headers.get('Access-Control-Allow-Origin')).toBe('https://wudn9922.github.io');
    expect(response.headers.get('Access-Control-Allow-Headers')!.split(', ')).toContain('x-atlas-token');
    expect(response.headers.get('Access-Control-Max-Age')).toBe('86400');
    const foreign = await h.request(QUERY, 'line-token-user-0001', { headers: { Origin: 'https://example.com' } });
    expect(foreign.status).toBe(403);
    expect(h.lineCalls).toHaveLength(0);
  });
});

describe('market-chart MEXC public candles endpoint (offline)', () => {
  const spot = 'mexcMarket=spot&mexcPair=BTC%2FUSDT';
  const futures = 'mexcMarket=futures&mexcPair=BTC_USDT';
  const origin = 'https://wudn9922.github.io';
  const spotPayload = [[1795651200000, '220', '241', '217', '225', '10', 1795737599999, '2300']];
  const futuresPayload = {
    success: true, code: 0, data: { time: [1795651200], open: [219], high: [241], low: [217], close: [227], vol: [10] },
  };

  it('sends one unsigned request to the fixed spot endpoint and returns only MEXC data', async () => {
    const h = harness({ mexcResponse: () => Response.json(spotPayload.map(row => [...row, { credential: 'ignored' }])) });
    const response = await h.request(spot, 'line-token-user-0001', { headers: {
      Origin: origin, Cookie: 'fixture-session=ignored', 'X-MEXC-APIKEY': 'ignored', 'X-Other-Token': 'ignored',
    } });
    expect(response.status).toBe(200);
    expect(response.headers.get('Access-Control-Allow-Origin')).toBe(origin);
    expect(response.headers.get('Cache-Control')).toBe('private, max-age=60');
    expect(await response.json()).toEqual(spotPayload.map(row => row.slice(0, 6)));
    expect(h.mexcCalls).toHaveLength(1);
    expect(h.mexcCalls[0]!.url.href).toBe('https://api.mexc.com/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=180');
    expect(h.mexcCalls[0]!.init).toMatchObject({
      method: 'GET', credentials: 'omit', redirect: 'error', headers: { Accept: 'application/json' },
    });
    expect(Object.keys(h.mexcCalls[0]!.init!.headers!)).toEqual(['Accept']);
    expect(h.calls.every(c => c.hostname === 'api.mexc.com' || c.href === lineIdToken.LINE_VERIFY_URL)).toBe(true);
    expect(h.quota.rpcCalls).toHaveLength(1);
  });

  it('uses the distinct contract and a bounded Unix-seconds Day1 request for futures', async () => {
    const now = Date.parse('2026-12-02T10:12:23Z');
    const h = harness({ now, mexcResponse: () => Response.json({
      ...futuresPayload, upstreamToken: 'ignored',
      data: { ...futuresPayload.data, realOpen: [123], extra: { key: 'ignored' } },
    }) });
    const response = await h.request(futures);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(futuresPayload);
    expect(h.mexcCalls).toHaveLength(1);
    const url = h.mexcCalls[0]!.url;
    expect(url.origin + url.pathname).toBe('https://api.mexc.com/api/v1/contract/kline/BTC_USDT');
    expect(Object.fromEntries(url.searchParams)).toEqual({
      interval: 'Day1',
      start: String(Date.parse('2026-12-02T00:00:00Z') / 1000 - 179 * 86400),
      end: String(now / 1000),
    });
    expect(h.quota.rpcCalls).toHaveLength(1);
  });

  it.each([
    'mexcPair=BTC%2FUSDT', 'mexcMarket=spot', 'mexcMarket=quote&mexcPair=BTC%2FUSDT',
    'mexcMarket=spot&mexcPair=BTC_USDT', 'mexcMarket=futures&mexcPair=BTC%2FUSDT',
    'mexcMarket=spot&mexcPair=btc%2FUSDT', 'mexcMarket=spot&mexcPair=BTC%2FEUR',
    'mexcMarket=spot&mexcPair=USDT%2FUSDT', 'mexcMarket=futures&mexcPair=USDT_USDT',
    'mexcMarket=spot&mexcPair=BTC%2FUSDT%0A', 'mexcMarket=spot&mexcPair=BTC%2FUSDT%26limit%3D999',
    'mexcMarket=futures&mexcPair=..%2FBTC_USDT',
    'mexcMarket=spot&mexcPair=A12345678901234567890%2FUSDT',
    spot + '&mexcPair=ETH%2FUSDT', spot + '&mexcMarket=futures', spot + '&quotes=AAPL',
  ])('rejects invalid, ambiguous and override-bearing requests without upstream work: %s', async query => {
    const h = harness();
    const response = await h.request(query);
    expect(response.status).toBe(400);
    expect(await response.json()).toMatchObject({ error: { code: 'mexc_invalid_request' } });
    expect(h.mexcCalls).toHaveLength(0);
  });

  it('keeps CORS, allowed methods, authorization and quota before all MEXC upstream work', async () => {
    const small = { user: { window: 1, daily: 5 }, cloud: { window: 1, daily: 5 }, siteDaily: 5 };
    const h = harness({ limits: small, mexcResponse: () => Response.json(spotPayload) });
    expect((await h.request(spot, null, { headers: { Origin: 'https://elsewhere.test' } })).status).toBe(403);
    expect((await h.request(spot, null, { headers: { Origin: origin }, method: 'OPTIONS' })).status).toBe(204);
    expect((await h.request(spot, null, { method: 'POST' })).status).toBe(405);
    expect((await h.request(spot, null)).status).toBe(401);
    expect(h.mexcCalls).toHaveLength(0);
    expect((await h.request(spot)).status).toBe(200);
    const refused = await h.request(futures);
    expect(refused.status).toBe(429);
    expect(await refused.json()).toMatchObject({ ok: false, code: 'USER_WINDOW' });
    expect(h.mexcCalls).toHaveLength(1);
  });

  it.each([
    [spot, () => Response.json({ code: 10007, msg: 'ignored' }, { status: 400 })],
    [futures, () => Response.json({ success: false, code: 1001, message: 'ignored' })],
    [spot, () => Response.json([])],
    [futures, () => Response.json({ success: true, code: 0, data: { time: [], open: [], high: [], low: [], close: [], vol: [] } })],
  ])('reports a recognized unknown pair or empty candle set as an honest no-data state', async (query, mexcResponse) => {
    const h = harness({ mexcResponse });
    const response = await h.request(query);
    expect(response.status).toBe(404);
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await response.json()).toMatchObject({ error: { code: 'mexc_pair_unavailable' } });
    expect(h.mexcCalls).toHaveLength(1);
  });

  it.each([
    [spot, () => new Response('provider-secret', { status: 429 })],
    [spot, () => new Response('provider-secret', { status: 503 })],
    [spot, () => new Response(null, { status: 302, headers: { Location: 'https://elsewhere.test' } })],
    [spot, () => new Response('{"secret":"provider-secret"}')],
    [spot, () => new Response('[' + ' '.repeat(131072) + ']')],
    [spot, () => Response.json(Array.from({ length: 181 }, () => spotPayload[0]))],
    [spot, () => { throw new DOMException('provider-secret', 'TimeoutError'); }],
    [futures, () => Response.json({ success: true, code: 0, data: { ...futuresPayload.data, low: [] } })],
    [spot, () => Response.json([[1795651200000, { credential: 'provider-secret' }, '241', '217', '225', '10']])],
    [spot, () => Response.json([[1795651200000, '220', '241', '217', 'provider-secret', '10']])],
    [spot, () => Response.json([[1795651200000, '220', '241', '217', '225', '1e500']])],
    [futures, () => Response.json({ ...futuresPayload, data: { ...futuresPayload.data, vol: [['provider-secret']] } })],
  ])('sanitizes upstream failures without tripping the shared quota or trying another provider', async (query, mexcResponse) => {
    const h = harness({ mexcResponse });
    const response = await h.request(query);
    expect(response.status).toBe(502);
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    const body = await response.text();
    expect(JSON.parse(body)).toMatchObject({ error: { code: 'mexc_unavailable' } });
    expect(body).not.toContain('provider-secret');
    expect(h.mexcCalls).toHaveLength(1);
    expect(h.calls.every(c => c.hostname === 'api.mexc.com' || c.href === lineIdToken.LINE_VERIFY_URL)).toBe(true);
  });
});

describe('personal listed-stock history on the actual market-chart handler', () => {
  const env = { FINMIND_PRIVATE_FLOW_ENABLED: 'true', FINMIND_PRIVATE_FLOW_ACCOUNTS: USER + ',' + DEVICE, FINMIND_PRIVATE_FLOW_TOKEN: 'test-only' };
  const query = 'listedFlow=2330.TW';
  const now = Date.parse('2026-12-14T00:05:00+08:00');
  const day = { stock_id: '2330', date: '2026-12-11' };
  const flow = { ...day, name: 'Foreign_Investor', buy: 2501, sell: 4000 };
  const holding = { ...day, ForeignInvestmentShares: 8000, ForeignInvestmentSharesRatio: 3.2, ForeignInvestmentRemainingShares: 9999 };
  const stock = { 公司代號: '2330', 產業別: '24', 上市日期: '19940905' };
  const ok = (data: unknown[]) => Response.json({ status: 200, data });
  function fixture(flowData: () => Response = () => ok([flow]), positions: () => Response = () => ok([holding]), issuer = stock) {
    return vi.fn((url: URL, _init?: RequestInit) => {
      if (url.hostname === 'openapi.twse.com.tw') return Response.json([issuer]);
      return url.searchParams.get('dataset') === 'TaiwanStockShareholding' ? positions() : flowData();
    });
  }

  it('denies guests, forged identity, other cloud users, and missing or bad opt-ins before any data source', async () => {
    const listedResponse = fixture();
    const h = harness({ env, listedResponse });
    for (const token of [null, 'line-token-invalid-001', 'line-token-cloud-001']) {
      const answer = await h.request(query, token, { headers: { 'X-Account-Key': USER } });
      expect(answer.status).toBe(token === null || token === 'line-token-invalid-001' ? 401 : 403);
      expect(answer.headers.get('Cache-Control')).toContain('no-store');
    }
    for (const bad of [{}, { ...env, FINMIND_PRIVATE_FLOW_ENABLED: '' }, { ...env, FINMIND_PRIVATE_FLOW_TOKEN: '' },
      { ...env, FINMIND_PRIVATE_FLOW_ACCOUNTS: USER + ',*' }, { ...env, FINMIND_PRIVATE_FLOW_ACCOUNTS: '' }]) {
      expect((await harness({ env: bad, listedResponse }).request(query)).status).toBe(403);
    }
    expect(listedResponse).not.toHaveBeenCalled();
  });

  it('only offers the private chart to listed owners without probing the providers', async () => {
    const listedResponse = fixture();
    const h = harness({ env, listedResponse });
    const owner = await h.request('quotes=2330.TW');
    expect(owner.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await owner.json()).toMatchObject({ listedFlow: true });
    expect(await (await h.request('quotes=2330.TW', 'line-token-cloud-001')).json()).not.toHaveProperty('listedFlow');
    expect(await (await harness().request('quotes=2330.TW')).json()).not.toHaveProperty('listedFlow');
    expect(await (await h.request('quotes=6488.TWO')).json()).not.toHaveProperty('listedFlow');
    expect(listedResponse).not.toHaveBeenCalled();
  });

  it('follows the owner: the admin and the admin-granted secondary account, even with no extra accounts listed', async () => {
    const owners = { FINMIND_PRIVATE_FLOW_ENABLED: 'true', FINMIND_PRIVATE_FLOW_TOKEN: 'test-only' };
    const secondary = { key: CLOUD as string | null, missingTable: false };
    const listedResponse = fixture();
    const h = harness({ now, env: { ...owners, FUGLE_SELF_ACCOUNT_GRANTS: 'true' }, listedResponse, secondary });
    for (const token of ['line-token-admin-001', 'line-token-cloud-001']) {
      expect((await h.request(query, token)).status).toBe(200);
      expect(await (await h.request('quotes=2330.TW', token)).json()).toMatchObject({ listedFlow: true });
    }
    expect((await h.request(query)).status).toBe(403);
    expect(await (await h.request('quotes=2330.TW')).json()).not.toHaveProperty('listedFlow');
    // Revoking the secondary grant, a missing grant table, or switching the grant feature off closes it again.
    secondary.key = null;
    expect((await h.request(query, 'line-token-cloud-001')).status).toBe(403);
    secondary.key = CLOUD; secondary.missingTable = true;
    expect((await h.request(query, 'line-token-cloud-001')).status).toBe(403);
    secondary.missingTable = false;
    const off = harness({ now, env: owners, listedResponse, secondary });
    expect((await off.request(query, 'line-token-cloud-001')).status).toBe(403);
    expect((await off.request(query, 'line-token-admin-001')).status).toBe(200);
  });

  it('only accepts one exact listed equity, verified against the TWSE issuer directory', async () => {
    const listedResponse = fixture();
    const h = harness({ env, listedResponse, now });
    for (const invalid of ['6488.TWO', '0050.TW', '9101.TW', 'AAPL', '2330.TW&account=' + USER, '2330.TW&' + query])
      expect((await h.request('listedFlow=' + invalid)).status).toBe(400);
    expect(listedResponse).not.toHaveBeenCalled();
    expect((await h.request('listedFlow=6488.TW')).status).toBe(404);
    expect(listedResponse).toHaveBeenCalledTimes(1);
  });

  it('uses a fresh identity per call and only returns net shares plus independent ownership; zero is real', async () => {
    const listedResponse = fixture(() => ok([{ ...flow, name: 'Foreign_Dealer_Self', buy: 9000 },
      flow, { ...flow, date: '2026-12-10', sell: flow.buy }, { ...flow, date: '2026-12-14', sell: 0 }]));
    const h = harness({ now, env, listedResponse });
    const response = await h.request(query);
    expect(response.status).toBe(200);
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await response.json()).toEqual({ status: 'ok', symbol: '2330.TW', flow: [
      { date: '2026-12-10', net: 0 }, { date: day.date, net: -1499 }, { date: '2026-12-14', net: 2501 }],
      holdings: [{ date: day.date, count: 8000, pct: 3.2 }] });
    expect(listedResponse.mock.calls[0]![1]?.headers).toBeUndefined();
    const calls = listedResponse.mock.calls.slice(1);
    expect(calls.map(([url]) => url.searchParams.get('dataset'))).toEqual(['TaiwanStockInstitutionalInvestorsBuySell', 'TaiwanStockShareholding']);
    for (const [url, init] of calls) {
      expect(url.origin + url.pathname).toBe('https://api.finmindtrade.com/api/v4/data');
      expect(Object.fromEntries(url.searchParams)).toMatchObject({ data_id: '2330', start_date: '2025-12-14', end_date: '2026-12-14' });
      expect(url.href).not.toContain(env.FINMIND_PRIVATE_FLOW_TOKEN);
      expect(init).toMatchObject({ redirect: 'error', cache: 'no-store', headers: { Authorization: 'Bearer test-only' } });
    }
    await h.request(query);
    expect(h.lineCalls).toHaveLength(2);
    expect((await h.request(query, DEVICE_TOKEN)).status).toBe(200);
  });

  it('distinguishes quota and no data, rejects mismatches and does not forward upstream diagnostics', async () => {
    for (const [status, provider] of [
      ['quota', () => new Response('private-error', { status: 402 })],
      ['quota', () => Response.json({ status: 402, msg: 'private-error' })],
      ['empty', () => ok([])],
      ['unavailable', () => ok([{ ...flow, stock_id: '2317' }])],
      ['unavailable', () => ok([flow, flow])],
      ['unavailable', () => ok([{ ...flow, buy: null }])],
      ['unavailable', () => ok([{ ...flow, date: '2026-02-29' }])],
      ['unavailable', () => { throw new Error('private-error'); }],
    ] as const) {
      const listedResponse = fixture(provider);
      const h = harness({ env, now, listedResponse });
      expect(await (await h.request(query)).json()).toEqual({ symbol: '2330.TW', status });
      expect(listedResponse).toHaveBeenCalledTimes(2);
      expect(h.warn).not.toHaveBeenCalled();
    }
    const listedResponse = fixture(undefined, () => new Response('', { status: 402 }), { ...stock, 上市日期: '20261210' });
    expect(await (await harness({ env, now, listedResponse }).request(query)).json())
      .toEqual({ symbol: '2330.TW', status: 'ok', flow: [{ date: day.date, net: -1499 }], holdings: 'quota' });
    expect(listedResponse.mock.calls[1]![0].searchParams.get('start_date')).toBe('2026-12-10');
  });
});

describe('analyst EPS, for the owner only', () => {
  const query = 'analystEps=CRM', admin = 'line-token-admin-001', secondaryToken = 'line-token-cloud-001';
  const raw = (value: number) => ({ raw: value, fmt: String(value) });
  const payload = { quoteSummary: { result: [{
    earningsHistory: { history: [
      { period: '-1q', quarter: { fmt: '2026-10-31' }, epsActual: raw(4.14), epsEstimate: raw(3.3), currency: 'USD', surprisePercent: raw(0.25) },
      { period: '-2q', quarter: { fmt: '2026-07-31' }, epsActual: raw(3), epsEstimate: {}, currency: 'USD' },
      { period: '-3q', quarter: { fmt: '2026-04-30' }, epsActual: raw(20), epsEstimate: raw(20), currency: 'TWD' },
      { period: '-4q', quarter: {}, epsActual: raw(1), currency: 'USD' }] },
    earningsTrend: { trend: [
      { period: '0q', endDate: '2027-01-31', earningsEstimate: { avg: raw(3.43), numberOfAnalysts: raw(42), earningsCurrency: 'USD' }, revenueEstimate: { avg: raw(1) } },
      { period: '+5y', endDate: '2031-01-31', earningsEstimate: { avg: raw(9), earningsCurrency: 'USD' } },
      { period: '0y', endDate: '2027-01-31', earningsEstimate: { avg: {}, earningsCurrency: 'USD' } }] },
  }] } };
  function yahoo(answer: () => Response = () => Response.json(payload)) {
    let crumbs = 0;
    return vi.fn((url: URL, _init?: RequestInit) => {
      if (url.hostname === 'fc.yahoo.com') return new Response('', { status: 404, headers: { 'Set-Cookie': 'A3=visitor; Path=/; Secure' } });
      if (url.pathname.endsWith('/getcrumb')) return new Response('crumb-' + ++crumbs);
      return answer();
    });
  }
  const summaries = (mock: ReturnType<typeof yahoo>) => mock.mock.calls.filter(([url]) => url.pathname.includes('quoteSummary'));

  it('answers the admin and the account the admin granted to themself, and nobody else', async () => {
    const analystResponse = yahoo(), secondary = { key: CLOUD as string | null };
    const h = harness({ analystResponse, secondary, env: { FUGLE_SELF_ACCOUNT_GRANTS: 'true' } });
    for (const token of [null, 'line-token-invalid-001', 'line-token-user-0001', DEVICE_TOKEN]) {
      const answer = await h.request(query, token, { headers: { 'X-Account-Key': ADMIN } });
      expect(answer.status).toBe(token === null || token === 'line-token-invalid-001' ? 401 : 403);
      expect(answer.headers.get('Cache-Control')).toContain('no-store');
    }
    expect(analystResponse).not.toHaveBeenCalled();
    for (const token of [admin, secondaryToken]) {
      const answer = await h.request(query, token);
      expect(answer.status).toBe(200);
      expect(answer.headers.get('Cache-Control')).toBe('private, no-store');
      expect(await answer.json()).toEqual({ symbol: 'CRM',
        quarters: [{ end: '2026-10-31', actual: 4.14, estimate: 3.3 }, { end: '2026-07-31', actual: 3, estimate: null }],
        next: [{ period: '0q', end: '2027-01-31', estimate: 3.43, analysts: 42 }] });
    }
    secondary.key = null;
    expect((await h.request(query, secondaryToken)).status).toBe(403);
    expect(summaries(analystResponse)).toHaveLength(2);
    expect((await harness({ analystResponse, secondary: { key: CLOUD } }).request(query, secondaryToken)).status).toBe(403);
  });

  it('only accepts one US ticker and nothing next to it', async () => {
    const analystResponse = yahoo(), h = harness({ analystResponse });
    for (const bad of ['2330.TW', '%5EGSPC', 'crm', 'CRM/../X', '', 'CRM&symbol=AAPL', 'CRM&' + query, 'CRM&listedFlow=2330.TW'])
      expect([400, 403]).toContain((await h.request('analystEps=' + bad, admin)).status);
    expect(analystResponse).not.toHaveBeenCalled();
    expect((await h.request('analystEps=BRK-B', admin)).status).toBe(200);
  });

  it('renews a refused crumb once, and pauses after a 429 without telling why', async () => {
    let refuse = 1;
    const renewed = yahoo(() => refuse-- > 0 ? new Response('private', { status: 401 }) : Response.json(payload));
    const h = harness({ analystResponse: renewed });
    expect((await h.request(query, admin)).status).toBe(200);
    expect(summaries(renewed).map(([url]) => url.searchParams.get('crumb'))).toEqual(['crumb-1', 'crumb-2']);
    expect(summaries(renewed)[0]![1]?.headers).toMatchObject({ Cookie: 'A3=visitor' });
    const stubborn = yahoo(() => new Response('private', { status: 401 }));
    expect((await harness({ analystResponse: stubborn }).request(query, admin)).status).toBe(503);
    expect(summaries(stubborn)).toHaveLength(2);

    const limited = yahoo(() => new Response('private', { status: 429 })), busy = harness({ analystResponse: limited });
    for (let i = 0; i < 3; i++) {
      const answer = await busy.request(query, admin);
      expect([answer.status, await answer.json()]).toEqual([503, { status: 'unavailable' }]);
    }
    expect(summaries(limited)).toHaveLength(1);
    busy.advance(16 * 60_000);
    await busy.request(query, admin);
    expect(summaries(limited)).toHaveLength(2);
    expect(busy.warn).not.toHaveBeenCalled();
  });

  it('has nothing for a company nobody covers', async () => {
    const h = harness({ analystResponse: yahoo(() => new Response('', { status: 404 })) });
    expect(await (await h.request(query, admin)).json()).toEqual({ symbol: 'CRM', quarters: [], next: [] });
  });
});
