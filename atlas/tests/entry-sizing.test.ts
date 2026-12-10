import { describe, expect, it } from 'vitest';
import { resolveEntryStop, sizeEntry, defaultPolicy, type StopInput, type SizingInput } from '../src/risk/entrySizing';
import { drawingLevels, previousMA, entryQuoteState, observedStopTouch } from '../src/risk/entrySources';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import type { IndicatorInstance } from '../src/indicators/IndicatorRegistry';
import type { Drawing } from '../src/drawing/DrawingModel';

const base: StopInput = { entry: '98.5', strategy: 'ma', ma: '94', key: '80', manual: '70', distancePct: '6', tickRule: 'unverified' };
const size: SizingInput = { capital: '100000', entry: '100', stop: '95', risk: { kind: 'percent', value: '1' }, lot: 1, buyPct: '0.1', sellPct: '0.1', shockPct: '30' };
describe('strategy stops', () => {
  it.each(['boxBreak','highBreak'] as const)('%s chooses a valid MA up to and including 6%, otherwise the breakout key', strategy => {
    for (const [ma, price, source] of [['94.01','92.59985','ma'],['94','92.59','ma'],['93.99','78.8','key'],['101','78.8','key'],['','78.8','key']]) {
      expect(resolveEntryStop({ ...base, strategy, ma })).toMatchObject({ ok: true, price, source });
    }
    expect(resolveEntryStop({ ...base, strategy, distancePct:'5.99' })).toMatchObject({ price:'78.8' });
  });
  it('implements each initial strategy without ATR or future confirmation', () => {
    for (const strategy of ['boxBottom', 'priorLow'] as const) expect(resolveEntryStop({ ...base, strategy })).toMatchObject({ price:'80' });
    expect(resolveEntryStop(base)).toMatchObject({ price:'92.59' });
    expect(resolveEntryStop({ ...base, strategy:'manual' })).toMatchObject({ price:'70' });
    expect(resolveEntryStop({ ...base, ma:null }).ok).toBe(false);
    expect(resolveEntryStop({ ...base, strategy:'manual', manual:base.entry }).ok).toBe(false);
  });
  it.each([['9.999','9.99'],['10.049','10'],['49.999','49.95'],['50.099','50'],['100.99','100.5'],['500.9','500'],['1009.99','1005']])('rounds TW catalog stock %s down to %s', (manual,price) => {
    expect(resolveEntryStop({...base, entry:'2000', manual, strategy:'manual', tickRule:'tw-stock'})).toMatchObject({price});
  });
});
describe('initial sizing', () => {
  it('US: exact risk, integer shares, both fees, stress from entry', () => {
    expect(sizeEntry(size)).toMatchObject({ shares:'192', riskBudget:'1000', perShareRisk:'5.195', invested:'19219.2',
      stopLoss:'997.44', stopPct:'0.99744', stressLoss:'5792.64', stressPct:'5.79264' });
  });
  it('TW: lots round down before multiplying by 1000; odd lots retain individual shares', () => {
    const tw = { ...size, capital:'1000000', buyPct:'0.3', sellPct:'0.3', shockPct:'10' };
    expect(sizeEntry({...tw, lot:1000})).toMatchObject({shares:'1000', perShareRisk:'5.585', stopLoss:'5585', stressLoss:'10570'});
    expect(sizeEntry(tw)?.shares).toBe('1790');
    expect(sizeEntry({...tw, capital:'1000', lot:1000})?.shares).toBe('0');
    expect(defaultPolicy('TW')).toMatchObject({riskPct:'1', distancePct:'6',shockPct:'10'});
  });
  it('no capital cap; stress has no influence on size; fixed risk also needs a valid denominator', () => {
    const input = { ...size, stop:'99.9', risk:{kind:'amount',value:'1000'} as const };
    expect(sizeEntry(input)).toMatchObject({ shares:'3334', exceedsCapital:true });
    expect(sizeEntry({...input, shockPct:'99'})?.shares).toBe('3334');
    for (const extra of [{capital:null},{stop:'100'},{buyPct:'-1'},{sellPct:'100'},{shockPct:'102'},{entry:'NaN'}]) {
      expect(sizeEntry({...input,...extra})).toBeNull();
    }
  });
  it('floors exact affordable share counts without binary rounding drift', () => {
    expect(sizeEntry({...size, capital:'100',entry:'0.3',stop:'0.2',buyPct:'0',sellPct:'0'})?.shares).toBe('10');
  });
});
describe('technical sources', () => {
  const bars: BarResult = {bars: [2,4,100].map((close,i) => ({time:Date.UTC(2026,11,1+i,14,30)/1000,open:close,high:close,low:close,close,volume:9})),source:'test',session:'regular',delayed:false,adjusted:true,priceBasis:'split-adjusted'};
  const indicator: IndicatorInstance = {id:'i',symbol:'EX',type:'SMA',period:2,source:'close',visible:true,locked:false,lineWidth:1,color:'#fff',scope:{timeframe:'1D'}};
  it('requires verified expected day on the same basis; ignores forming bar and rejects stale, wrong stock, or wrong scope', () => {
    expect(previousMA('EX',bars,'2026-12-02',indicator)).toBe(3);
    expect(previousMA('EX',bars,'2026-12-04',indicator)).toBeNull();
    expect(previousMA('EX',bars,null,indicator)).toBeNull();
    expect(previousMA('EX',{...bars,priceBasis:'unknown'},'2026-12-02',indicator)).toBeNull();
    expect(previousMA('EX',{...bars,sourceStale:true},'2026-12-02',indicator)).toBeNull();
    expect(previousMA('OTHER',bars,'2026-12-02',indicator)).toBeNull();
    expect(previousMA('EX',bars,'2026-12-02',{...indicator,scope:{timeframe:'5m'}})).toBeNull();
  });
  it('selects prices only from visible same-stock daily rectangles or separately assigned horizontal references', () => {
    const rect = {id:'a', type:'rectangle',visible:true,symbol:'EX',scope:{timeframes:'all'},points:[{price:10},{price:20}]} as Drawing;
    const levels = [rect, {...rect,symbol:'OTHER'}, {...rect,visible:false}, {...rect,id:'b',type:'ray'} as Drawing];
    expect(drawingLevels(levels,'EX','boxBottom').map(d=>d.price)).toEqual([10]);
    expect(drawingLevels(levels,'EX','boxBreak').map(d=>d.price)).toEqual([20]);
    expect(drawingLevels(levels,'EX','priorLow').map(d=>d.id)).toEqual(['b']);
  });
});

describe('observed quote time, not retrieval time or guessed halt', () => {
  const now = Date.parse('2026-12-07T02:00:00Z');
  const quote: Quote = { symbol:'2330.TW', price:100, change:0, changePercent:0, asOf:now/1000-60, dataState:'live' };
  it('allows current regular-session print only; old, stale-cache or delayed prints never confirm a current touch', () => {
    expect(entryQuoteState(quote.symbol,quote,now)).toBe('live');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:now/1000-301,retrievedAt:now/1000},now)).toBe('stale');
    expect(entryQuoteState(quote.symbol,{...quote,cacheStatus:'stale'},now)).toBe('stale');
    expect(entryQuoteState(quote.symbol,{...quote,dataState:'delayed'},now)).toBe('delayed');
    expect(entryQuoteState(quote.symbol,quote,now+8*3600000,'2026-12-07')).toBe('closed');
    expect(entryQuoteState(quote.symbol,quote,now+8*3600000,null)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:now/1000-86400},now+8*3600000,'2026-12-07')).toBe('stale');
  });
  it('records a recent US delayed stop touch with its source time, never as a current or stale trigger', () => {
    const stamp = Date.parse('2026-12-07T15:30:00Z'), us: Quote = {...quote,symbol:'EX',dataState:'delayed',asOf:stamp/1000-60};
    const status = entryQuoteState(us.symbol,us,stamp);
    expect(status).toBe('delayed');
    expect(observedStopTouch(status,us,'100')).toMatch(/延遲報價已顯示觸及停損（.*23:29 台北）.*現況未確認/);
    expect(observedStopTouch(status,us,'99')).toBeNull();
    expect(observedStopTouch('live', us,'101')).toContain('最近盤中報價');
    expect(observedStopTouch('stale',us,'101')).toBeNull();
    expect(observedStopTouch('unknown',us,'101')).toBeNull();
  });
  it('unavailable / future / wrong-symbol prints cannot establish a current quote or halt', () => {
    expect(entryQuoteState(quote.symbol,null,now)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:now/1000+1},now)).toBe('unknown');
    expect(entryQuoteState('AAPL',quote,now)).toBe('unknown');
  });
});
