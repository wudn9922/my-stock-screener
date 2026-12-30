import { describe, it, expect, vi } from 'vitest';
import { EdgeYahooProvider } from '../src/market-data/EdgeYahooProvider';
import { MarketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import { normalizeYahooHourlyResponse, normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import type { CalendarSession } from '../src/market-data/MarketCalendar';
import { ema } from '../src/indicators/ExponentialMovingAverage';

type Row = [number, number|null, number|null, number|null, number|null, number|null];
const stamp = (d: string, time: string) => Date.parse(d + 'T' + time + 'Z') / 1000;
const eve = '2026-12-24', friday = '2026-11-27', regular = '2026-12-23';
function scheduled(date: string, earlyClose = true): CalendarSession {
  return { open: stamp(date, '14:30'), close: stamp(date, earlyClose ? '18:00' : '21:00'), earlyClose };
}
const schedule = (sessions: Record<string, CalendarSession|null>) => ({ sessionForDate: (_market: string, day: string) => sessions[day] });
const unknown = schedule({});
function packet(granularity: string, rows: Row[], period: CalendarSession | null, symbol = 'NVDA', instrumentType = 'EQUITY') {
  return { chart: { result: [{ meta: { symbol, currency: 'USD', exchangeTimezoneName: 'America/New_York',
    instrumentType, dataGranularity: granularity, ...(period && { currentTradingPeriod: { regular: { start: period.open, end: period.close } } }) },
  timestamp: rows.map(r => r[0]), indicators: { quote: [{ open: rows.map(r=>r[1]), high: rows.map(r=>r[2]),
    low: rows.map(r=>r[3]), close: rows.map(r=>r[4]), volume: rows.map(r=>r[5]) }] } }] } };
}
const { close } = scheduled(eve);
const row = (time: number, volume: number|null = 10): Row => [time,141.01,142.34,140.85,141.83,volume];
const hourly = (date = eve, period = scheduled(date), validLast = false) => {
  const c = scheduled(date).close;
  // Known 60m observations: 12:30 is all null, and the bogus 13:00 row opens at 142.37 and closes at 140.85.
  return packet('60m', [row(c-5400), validLast ? row(c-1800,12345) : [c-1800,null,null,null,null,null],
    [c,142.37,142.37,140.85,140.85,0]],period);
};
const providerFor = (sixty: unknown, thirty?: unknown, now = close+3600) => {
  const calls: string[] = [];
  const access = new MarketProxyAccess(staticTokenSource('fixture-only'));
  const provider = new EdgeYahooProvider('https://example.invalid/market-chart', { access, now: () => now*1000,
    fetcher: async input => {
      const interval = new URL(String(input)).searchParams.get('interval')!; calls.push(interval);
      return new Response(JSON.stringify(interval === '60m' ? sixty : thirty ?? {}), { status: interval === '30m' && !thirty ? 404 : 200 });
    } });
  return {provider,calls};
};
describe('US regular-session Yahoo candle boundaries', () => {
  it.each([['5m',5,142],['15m',15,141.33],['30m',30,140.85]] as const)('rejects the reported non-flat %s NVDA close-time row, including from EMA', (tf, minutes, fakeClose) => {
    const last = close - minutes*60;
    const raw = packet(tf, [[last-minutes*60,141,142,140,141,500],row(last,4983680),
      [close,141.83,142.34,Math.min(141.83,fakeClose),fakeClose,0]],scheduled(eve));
    const data = normalizeYahooResponse(raw,close+3600,tf,'NVDA',unknown);
    expect(data.bars.map(b => b.time)).toEqual([last-minutes*60,last]);
    expect(data.bars.at(-1)).toMatchObject({ close:141.83,volume:4983680 });
    expect(data.latestBarAt).toBe(last);
    expect(ema(data.bars,2)).toEqual([{time:last,value:(141+141.83)/2}]);
  });
  it('uses the historical NYSE day even when Yahoo describes another day; calendar wins disagreement', () => {
    const {close:c} = scheduled(friday);
    const rows = [row(c-900,0),row(c,0),row(c+900,0)];
    for (const period of [scheduled(eve),scheduled(friday,false)]) {
      const data = normalizeYahooResponse(packet('15m',rows,period,'SPY','ETF'),close,'15m','SPY',schedule({[friday]:scheduled(friday)}));
      expect(data.bars.map(b=>b.time)).toEqual([c-900]);
    }
    expect(normalizeYahooResponse(packet('15m',rows,scheduled(eve)),close,'15m','NVDA',unknown).bars).toHaveLength(3);
    expect(normalizeYahooResponse(packet('15m',rows,scheduled(friday)),close,'15m','NVDA',schedule({[friday]:null})).bars).toHaveLength(3);
  });
  it('preserves regular 16:00 boundaries, source nulls and positive prints without reclassifying indexes', () => {
    const s = scheduled(regular,false), c = s.close;
    const rows = [row(c-300,0),row(c,0),row(c+3,null),row(c+4,7)];
    const value = normalizeYahooResponse(packet('5m',rows,s),c+300,'5m','NVDA',unknown);
    expect(value.bars.map(b=>b.time)).toEqual([c-300,c+3,c+4]);
    expect(value.missingVolumeAt).toEqual([c+3]);
    expect(value.bars.find(b=>b.time===c+3)?.volumeUnknown).toBe(true);
    expect(normalizeYahooResponse(packet('5m',rows,s,'^GSPC','INDEX'),c+300,'5m','^GSPC',unknown).bars).toHaveLength(4);
  });
  it('leaves daily post-market quotes and a TW close observation untouched', () => {
    const daily = packet('1d',[row(close-86400),row(close-12600)],scheduled(eve));
    Object.assign(daily.chart.result[0].meta,{regularMarketTime:close,regularMarketPrice:141.83,
      postMarketTime:close+300,postMarketPrice:142});
    expect(normalizeYahooResponse(daily,close+360,'1D','NVDA',unknown).quote?.extended?.post)
      .toEqual({asOf:close+300,price:142});
    const twClose = stamp(eve,'05:30');
    const tw = packet('5m',[row(twClose-300),[twClose,100,100,100,100,0]],null,'2330.TW');
    Object.assign(tw.chart.result[0].meta,{currency:'TWD',exchangeTimezoneName:'Asia/Taipei'});
    const chart = normalizeYahooResponse(tw,twClose+300,'5m','2330.TW',unknown);
    expect(chart.latestBarAt).toBe(twClose);
    expect(chart.sessionCloseObservations).toEqual([twClose]);
  });
  it('preserves the old 5m flat-only fallback when neither source knows the session', () => {
    const c = scheduled(regular,false).close;
    const rows:Row[]=[row(c-300),[c,141,141,141,141,0],row(c+300,0)];
    expect(normalizeYahooResponse(packet('5m',rows,null),c+301,'5m','NVDA',unknown).bars.map(b=>b.time)).toEqual([c-300,c+300]);
    expect(normalizeYahooResponse(packet('15m',rows,null),c+301,'15m','NVDA',unknown).bars).toHaveLength(3);
  });
  it('same 1H provider entry as the chart: restores only the exact 12:30 native 30m candle and deduplicates reads', async () => {
    const receipt = row(close-1800,23456);
    const { provider,calls } = providerFor(hourly(),packet('30m',[row(close-3600),receipt,row(close,0)],scheduled(eve)));
    for(let n=0;n<2;n++) {
      const data=await provider.getBars('NVDA','1H');
      expect(data.latestBarAt).toBe(close-1800);
      expect(data.bars.map(b=>b.time)).toEqual([close-5400,close-1800]);
      expect(data.bars.at(-1)).toEqual({time:receipt[0],open:receipt[1],high:receipt[2],low:receipt[3],close:receipt[4],volume:receipt[5]});
    }
    expect(calls).toEqual(['60m','30m']);
  });
  it.each(['missing','previous-date','wrong-symbol','wrong-interval','duplicate','invalid-ohlc'] as const)('keeps a hole, never the mixed hourly row: %s', async reason => {
    const t = close-1800;
    const rows:Row[] = reason==='previous-date' ? [row(t-86400)] : reason==='duplicate' ? [row(t),row(t)]
      : reason==='invalid-ohlc' ? [[t,141,142,140,143,100]] : [row(t)];
    const half = reason==='missing' ? undefined : packet(reason==='wrong-interval'?'60m':'30m',rows,scheduled(eve),reason==='wrong-symbol'?'AMD':'NVDA');
    const {provider,calls}=providerFor(hourly(),half);
    expect((await provider.getBars('NVDA','1H')).bars.map(b=>b.time)).toEqual([close-5400]);
    expect(calls).toEqual(['60m','30m']);
  });
  it('keeps missing volume missing on a genuine 30m recovery',async()=>{
    const bar = await normalizeYahooHourlyResponse(hourly(),close,'NVDA',async()=>packet('30m',[row(close-1800,null)],scheduled(eve)),unknown);
    expect(bar.bars.at(-1)).toMatchObject({time:close-1800,volumeUnknown:true}); expect(bar.missingVolumeAt).toEqual([close-1800]);
  });
  it('adds no 30m call for a normal session, an intact early-close tail or an unfinished half hour',async()=>{
    for(const [sixty,now] of [[hourly(regular,scheduled(regular,false)),scheduled(regular,false).close],
      [hourly(eve,scheduled(eve),true),close], [hourly(),close-1]] as const) {
      const {provider,calls}=providerFor(sixty,undefined,now);
      await provider.getBars('NVDA','1H');
      expect(calls).toEqual(['60m']);
    }
  });
  it('does not request an older early close outside the 30m source range', async () => {
    const load=vi.fn(), farLater=close+40*86400;
    const data=await normalizeYahooHourlyResponse(hourly(),farLater,'NVDA',load,schedule({[eve]:scheduled(eve)}));
    expect(load).not.toHaveBeenCalled(); expect(data.bars.map(b=>b.time)).toEqual([close-5400]);
  });
  it('does not use the wrong calendar day or disguise an abort while repairing a historical half hour',async()=>{
    const load = vi.fn(async () => { throw new DOMException('cancelled','AbortError'); });
    await expect(normalizeYahooHourlyResponse(hourly(friday,scheduled(eve)),close,'NVDA',load,schedule({[friday]:scheduled(friday)}))).rejects.toMatchObject({name:'AbortError'});
    expect(load).toHaveBeenCalledOnce();
  });
});
