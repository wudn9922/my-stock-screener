import { describe, expect, it } from 'vitest';
import { evaluateAlerts, usAlertDecisionBars } from '../src/alerts/AlertEngine';
import { restoreDividends } from '../src/chart/dividendView';
import { swingLevels } from '../src/holdings/swingCheck';
import { sma } from '../src/indicators/MovingAverage';
import { ema } from '../src/indicators/ExponentialMovingAverage';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { aggregateBars } from '../src/market-data/StaticSeriesProvider';
import type { Bar, BarResult, CorporateEvent, Timeframe } from '../src/market-data/MarketDataProvider';
import { confirmedCash, readDecisionDividends, type DividendReceipt } from '../src/market-data/usDecisionDividends';
import { alertSchema } from '../src/storage/schema';
import type { Drawing } from '../src/drawing/DrawingModel';

const symbol = 'O', market = getMarketProfile(symbol), day = 86400, ex = Date.parse('2026-10-08T13:30:00Z') / 1000;
const now = Date.parse('2026-10-08T22:00:00Z'), completed = { day: '2026-10-08', closesAt: ex + 6.5 * 3600 };
const action = (type: CorporateEvent['type'], time: number, value: number): CorporateEvent => ({ type, time, value, symbol, source: 'private provider' });
const receipt = (events: CorporateEvent[] = []): DividendReceipt => ({
  symbol, result: { status: 'available', events, source: 'private provider', asOf: now / 1000 },
});
const cash = receipt([action('dividend', ex, 5), action('split', ex, 2)]);
const bar = (time: number, close: number): Bar => ({ time, close, open: close, high: close + 1, low: close - 1, volume: 1000 });
const data = (bars: Bar[]): BarResult => ({ bars, asOf: now / 1000, market, source: 'test', delayed: true,
  session: 'regular', adjusted: true, priceBasis: 'split-adjusted' });
const flat = (close: number) => Array.from({ length: 60 }, (_, i) => bar(ex - (59 - i) * day, i === 59 ? close : 100));
const alert = (period: number, maType: 'SMA'|'EMA' = 'SMA', timeframe: Timeframe = '1D') =>
  alertSchema.parse({ id: 'ma', symbol, kind: 'ma', maType, timeframe, period, direction:'below', enabled:true });

describe('US cash decisions use private chart evidence, independent of the display choice', () => {
  it.each([['dividend only', 95, false], ['real decline', 92, true]] as const)('%s: both the stop and the MA crossing', (_, close, broken) => {
    const raw = flat(close), before = structuredClone(raw), result = data(raw);
    const levels = swingLevels(symbol, result, completed, now, 'unverified', undefined, cash);
    expect(levels.ok && !!levels.brokenOn).toBe(broken);
    expect(levels.ok && Number(levels.stop)).toBeCloseTo(98.5 * 0.95);
    expect(levels.ok && levels.close).toBe(close);
    for (const maType of ['SMA','EMA'] as const) {
      const start = evaluateAlerts([alert(20, maType)], raw.slice(0,-1), [], true).definitions;
      const decision = usAlertDecisionBars(symbol, result, '1D', cash, now);
      const actual = evaluateAlerts(start, raw, [], false, decision);
      expect(actual.events).toHaveLength(broken ? 1 : 0);
      if (broken) expect(actual.events[0]?.price).toBe(close);
    }
    expect(raw).toEqual(before);
  });
  it('rebases before the first ex-date candle, not on the previous day; the old stop is available for P&L', () => {
    const previous = { day:'2026-10-07', closesAt: completed.closesAt-day };
    const result = data(flat(95).slice(0,-1));
    const opening = Date.parse('2026-10-08T13:00:00Z');
    const seen = { symbol, result: { ...cash.result, asOf: opening / 1000 } };
    const levels = swingLevels(symbol,result,previous,opening,'unverified',undefined,seen);
    expect(levels).toMatchObject({ok:true, originalStop:'98.5', close:100, brokenOn:null});
    expect(levels.ok && Number(levels.stop)).toBeCloseTo(93.575);
    const earlier = opening - day * 1000;
    const earlierReceipt = {symbol, result:{...cash.result, asOf:earlier / 1000}};
    expect(confirmedCash(symbol,earlierReceipt,earlier)).toEqual([]);
  });
  it.each(['1D','1W'] as const)('%s SMA and EMA 20/50/200 match actual chart series, including a dividend within a week', timeframe => {
    const daily = Array.from({length: 1550}, (_, i) => bar(ex - (1549-i)*day, 55+(i%67)/4)).filter(b => {
      const n = new Date(b.time*1000).getUTCDay(); return n > 0 && n < 6;
    });
    const actions = [action('dividend', ex-42*day, 1.75), action('dividend', ex, 2.2), action('split', ex, 3)];
    const raw = timeframe === '1D' ? daily : aggregateBars(daily, timeframe, market);
    const shown = restoreDividends(raw, actions, timeframe, market, daily);
    const decision = usAlertDecisionBars(symbol, data(raw),timeframe,receipt(actions),now,daily);
    for (const period of [20,50,200]) for (const maType of ['SMA','EMA'] as const) {
      const expected = (maType === 'EMA' ? ema : sma)(shown,period).at(-1)?.value;
      const result = evaluateAlerts([alert(period,maType,timeframe)], raw, [], true, decision).definitions[0]!;
      expect(expected).toBeDefined();
      expect(shown.at(-1)!.close - result.baseline!).toBeCloseTo(expected!,10);
    }
  });
  it('missing, invalid, stale, another symbol or yesterday is not evidence of no dividends', async () => {
    const raw = flat(92), result = data(raw), start = evaluateAlerts([alert(20)], raw.slice(0,-1), [], true).definitions;
    for (const bad of [null, { ...cash, symbol:'VZ' }, receipt([ { ...action('dividend',ex,5),symbol:'VZ' } ]),
      {symbol,result:{...cash.result,cacheStatus:'stale' as const}}, {symbol,result:{...cash.result,asOf:now/1000-day}},
      {symbol,result:{source:'test',status:'unavailable' as const,events:[] as []}}, receipt([action('dividend',ex,110)])]) {
      expect(swingLevels(symbol,result,completed,now,'unverified',undefined,bad)).toMatchObject({ok:false,reason:'除息未確認，暫不判定停損'});
      const decision = usAlertDecisionBars(symbol,result,'1D',bad,now);
      expect(decision).toBeNull();
      const stopped = evaluateAlerts(start,raw,[],false,decision);
      expect(stopped.events).toEqual([]);
      const older = evaluateAlerts(stopped.definitions,raw.slice(0,-1),[],false,null);
      expect(older.definitions[0]?.lastEvaluated).toBe(raw.at(-1)?.time);
      expect(evaluateAlerts(stopped.definitions,raw,[],false,usAlertDecisionBars(symbol,result,'1D',cash,now)).events).toEqual([]);
    }
    const abort = new AbortController();
    const provider = { getCorporateEvents: async () => cash.result } as Parameters<typeof readDecisionDividends>[0];
    const old = await readDecisionDividends(provider, symbol, abort.signal);
    expect(confirmedCash('VZ',old,now)).toBeNull(); // even an empty reloaded list belongs to its own symbol
    expect(confirmedCash('VZ',receipt(),now)).toBeNull();
    abort.abort();
    expect(await readDecisionDividends(provider,symbol,abort.signal)).toBeNull();
  });
  it('horizontal, ray and ordinary price crossings still compare real execution prices even if dividend data is down', () => {
    const raw = flat(95);
    for (const type of ['horizontal','ray','level'] as const) {
      const a = alertSchema.parse({ id:'a',symbol,kind:type==='level'?'level':'drawing',timeframe:'1D',level:98,
        drawingId:'d',direction:'below',enabled:true });
      const draws: Drawing[] = type==='level' ? [] : [{id:'d',symbol,type,points:[{price:98,time:ex-day,timeframe:'1D',logical:1}],
        scope:{timeframes:'all'}, locked:false,visible:true,style:{color:'#ffffff',lineWidth:1}}];
      const start = evaluateAlerts([a],raw.slice(0,-1),draws,true,null);
      expect(evaluateAlerts(start.definitions,raw,draws,false,null).events[0]?.price).toBe(95);
    }
  });
});
