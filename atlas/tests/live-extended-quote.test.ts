import { describe, expect, it } from 'vitest';
import { extendedWindow, readExtendedTrade, usTicker } from '../src/market-data/liveExtendedQuote';
import { getMarketProfile, sessionDate } from '../src/market-data/MarketProfile';
import type { CalendarSession } from '../src/market-data/MarketCalendar';

const sec = (iso: string) => Date.parse(iso) / 1000;
const us = getMarketProfile('AAPL');
const rows: Record<string, CalendarSession> = Object.fromEntries([
  ['2026-07-01','13:30','20:00'], ['2026-11-25','14:30','21:00'], ['2026-11-27','14:30','18:00'],
].map(([date, open, close]) => [date, {open:sec(date+'T'+open+'Z'),close:sec(date+'T'+close+'Z'),earlyClose:close==='18:00'}]));
const calendar = {
  session: (_: typeof us, ms:number) => rows[sessionDate(ms/1000, us)] ?? null,
  sessionForDate: (_:'US'|'TW', day:string) => rows[day] ?? null,
  recentSessions: (_:'US'|'TW', day:string, n:number) => Object.keys(rows).filter(d=>d<=day).sort().slice(-n),
};
const minute = (date:string, times:number[], prices:(number|null)[], volumes:(number|null)[]) => ({chart:{result:[{
  meta:{symbol:'ANT',currency:'USD',instrumentType:'EQUITY',exchangeTimezoneName:'America/New_York',dataGranularity:'1m',
    currentTradingPeriod:{regular:{start:rows[date]!.open,end:rows[date]!.close}},
    regularMarketTime:rows[date]!.close,regularMarketPrice:100},
  timestamp:times,indicators:{quote:[{close:prices,volume:volumes}]},
}]}});
describe('live US extended minutes',()=>{
  it('uses actual DST/pre/post session boundaries, early close and holidays, not weekday rules',()=>{
    for(const [iso,mode] of [['2026-07-01T08:00Z','pre'],['2026-07-01T13:30Z',null],['2026-07-01T20:00Z','post'],
      ['2026-11-27T08:59Z',null],['2026-11-27T09:00Z','pre'],['2026-11-27T17:59Z',null],['2026-11-27T18:00Z','post'],
      ['2026-11-27T22:00Z',null],['2026-11-26T22:00Z',null]] as const) expect(extendedWindow(sec(iso),calendar)?.mode ?? null).toBe(mode);
    expect(['^GSPC','2330.TW','BTC-USD'].map(usTicker)).toEqual([false,false,false]);
  });
  it('uses only latest positive-volume minute within THIS session; out-of-order/future/zero regular prints cannot substitute',()=>{
    const day='2026-11-27', close=rows[day]!.close, now=close+600, w=extendedWindow(now,calendar)!;
    const raw=minute(day,[close-60,close+120,close+60,close+180,close+660],[123,103,102,500,700],[89,3,1,0,9]);
    expect(readExtendedTrade(raw,'ANT',w,now,calendar)).toEqual({mode:'post',price:103,asOf:close+120,source:'Yahoo',changePercent:expect.closeTo(3)});
    raw.chart.result[0]!.indicators.quote[0]!.volume=[89,null,0,0,9];
    expect(readExtendedTrade(raw,'ANT',w,now,calendar)).toBeNull();
    expect(()=>readExtendedTrade(raw,'AAPL',w,now,calendar)).toThrow();
  });
  it('accepts a verified prior complete close for premarket and never uses stale, non-final or mismatched-session meta',()=>{
    const day='2026-11-27', pre=rows[day]!.open-3600, w=extendedWindow(pre,calendar)!, raw=minute(day,[pre],[105],[1]);
    const meta=raw.chart.result[0]!.meta;
    for(const stamp of [rows['2026-11-25']!.close,rows['2026-11-25']!.close+60]) {
      meta.regularMarketTime=stamp; expect(readExtendedTrade(raw,'ANT',w,pre,calendar)?.changePercent).toBeCloseTo(5);
    }
    for(const stamp of [rows['2026-11-25']!.close-60,rows['2026-11-25']!.close+901,rows['2026-07-01']!.close,pre+60]) {
      meta.regularMarketTime=stamp; expect(readExtendedTrade(raw,'ANT',w,pre,calendar)).not.toHaveProperty('changePercent');
    }
    meta.regularMarketTime=rows['2026-11-25']!.close;meta.currentTradingPeriod.regular.end+=3600;
    expect(readExtendedTrade(raw,'ANT',w,pre,calendar)).not.toHaveProperty('changePercent');
    meta.instrumentType='ETF';expect(()=>readExtendedTrade(raw,'ANT',w,pre,calendar)).toThrow();
  });
});
