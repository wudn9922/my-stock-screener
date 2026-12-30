import { describe, expect, it } from 'vitest';
import { addToPosition, coinStep, planEntry, resolveEntryStop, sizeEntry, defaultPolicy, stopBeyondLiquidation, twoRPrice, type StopInput, type SizingInput } from '../src/risk/entrySizing';
import { completedDailyBars, drawingLevels, entryMaChoices, entryReference, lastMovingAverage, nearestLevelBelow, entryQuoteState, observedStopTouch, type CompletedEntrySession } from '../src/risk/entrySources';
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
  it('rejects a below-MA entry even when the 1.5% buffered stop would pass', () => {
    expect(resolveEntryStop({...base, entry:'3510', ma:'3706.77'})).toEqual({
      ok:false, reason:'目前價格在均線之下，均線進場不適用，可改用前低或手動停損。',
    });
    expect(resolveEntryStop({...base, entry:'98.5', ma:'99'}).ok).toBe(false);
    expect(resolveEntryStop({...base, entry:'98.5', ma:'98.5'}).ok).toBe(true);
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
  it('uses odd lots when one Taiwanese lot does not fit, and explains what a whole lot would lose', () => {
    const stop = resolveEntryStop({ ...base, entry:'3510', ma:'3400', tickRule:'tw-stock' });
    if (!stop.ok) throw new Error('test strategy must have a valid stop');
    const tw = { ...size, entry:'3510', stop:stop.price, capital:'1000000', buyPct:'0.3', sellPct:'0.3', cash:null, preferLots:true };
    expect(sizeEntry({ ...tw, lot:1000 })?.shares).toBe('0');
    expect(planEntry(tw)).toMatchObject({ shares:'53', unit:'odd', cappedBy:null, oneLot:{ loss:'185565', pct:'18.5565' } });
    const lowCash = { ...tw, capital:'8000', risk:{kind:'amount', value:'10000'} as const };
    expect(planEntry(lowCash)).toMatchObject({ shares:'2', cappedBy:'capital' });
    expect(planEntry({ ...tw, cash:'8000' })).toMatchObject({ shares:'2', cappedBy:'cash', riskShares:'53', stopLoss:'371.13' });
    for (const cash of ['0','-500']) expect(planEntry({ ...tw, cash })).toMatchObject({ shares:'0', cappedBy:'cash', riskShares:'53' });
    expect(planEntry({ ...tw, preferLots:false })).toMatchObject({ shares:'53', unit:'share', oneLot:null });
  });
  it('prefers whole lots when at least one fits, and falls back to odd lots when only cash forbids it', () => {
    const tw = { ...size, capital:'1000000', buyPct:'0.3', sellPct:'0.3', cash:null, preferLots:true };
    expect(planEntry(tw)).toMatchObject({ shares:'1000', unit:'lot', cappedBy:null, stopLoss:'5585', investedPct:'10.03' });
    expect(planEntry({ ...tw, cash:'150000' })).toMatchObject({ shares:'1000', unit:'lot', cappedBy:null });
    expect(planEntry({ ...tw, cash:'50000' })).toMatchObject({ shares:'498', unit:'odd', cappedBy:'cash', riskShares:'1000' });
  });
  it('caps by cash when known, otherwise by capital, and recomputes the loss for the smaller size', () => {
    const us = { ...size, stop:'99.9', cash:null, preferLots:false };
    expect(planEntry(us)).toMatchObject({ shares:'999', cappedBy:'capital', riskShares:'3334' });
    expect(planEntry({ ...us, cash:'1001' })).toMatchObject({ shares:'10', cappedBy:'cash', invested:'1001', stopLoss:'2.999' });
    expect(planEntry({ ...us, stop:'95', cash:'50000' })).toMatchObject({ shares:'192', cappedBy:null, stopLoss:'997.44' });
    expect(planEntry({ ...us, stop:'100' })).toBeNull();
  });
  it('2R reference is twice the price distance, on a Taiwan tick', () => {
    expect(twoRPrice('100','95','unverified')).toBe('110');
    expect(twoRPrice('3510','3345','tw-stock')).toBe('3840');
    expect(twoRPrice('100','100','unverified')).toBeNull();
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
  const session = {day:'2026-12-02',closesAt:Date.parse('2026-12-02T21:00:00Z')/1000};
  const now = Date.parse('2026-12-03T16:00:00Z');
  const bars: BarResult = {bars: [2,4,100].map((close,i) => ({time:Date.UTC(2026,11,1+i,14,30)/1000,open:close,high:close,low:close,close,volume:9})),source:'test',session:'regular',delayed:false,adjusted:true,priceBasis:'split-adjusted',archive:{status:'live',lastDate:session.day}};
  const indicator: IndicatorInstance = {id:'i',symbol:'EX',type:'SMA',period:2,source:'close',visible:true,locked:false,lineWidth:1,color:'#fff',scope:{timeframe:'1D'}};
  const ma = (result: BarResult | null, day: CompletedEntrySession | null = session, using = indicator, at = now) => {
    const history = completedDailyBars('EX', result, day, at);
    return history && [history.day, lastMovingAverage(history.bars, using)];
  };
  it('uses completed bars only, reports their date, and rejects another basis, simulated data or a wrong scope', () => {
    expect(ma(bars)).toEqual([session.day, 3]);
    // The date shown is the data's own date when the source lags behind the calendar.
    expect(ma(bars,{...session,day:'2026-12-04'})).toEqual(['2026-12-03', 52]);
    expect(ma({...bars,sourceStale:true})).toEqual([session.day, 3]);
    // No calendar: only days before today can be complete.
    expect(ma(bars,null)).toEqual([session.day, 3]);
    expect(ma({...bars,priceBasis:'unknown'})).toBeNull();
    expect(ma({...bars,dataState:'simulated'})).toBeNull();
    expect(ma(null)).toBeNull();
    expect(ma(bars,session,{...indicator,scope:{timeframe:'5m'}})).toEqual([session.day, null]);
    // Months-old bars must not produce a stop for today's price.
    const inJanuary = (day: string) => completedDailyBars('EX', bars, {...session,day}, Date.parse('2027-01-01T16:00:00Z'))?.tooOld;
    expect([inJanuary('2026-12-17'), inJanuary('2026-12-18')]).toEqual([false, true]);
  });
  it('drops a forming or conflicting same-day bar and falls back to the day before', () => {
    const quote: Quote = {symbol:'EX', price:4, asOf:session.closesAt - 60, change:2, changePercent:100, dataState:'live'};
    const live = {...bars,archive:undefined,quote};
    const before = ['2026-12-01', null];
    expect(ma(live)).toEqual(before);
    expect(ma({...live,asOf:session.closesAt - 60})).toEqual(before);
    expect(ma({...live,quote:{...quote,asOf:session.closesAt,price:5},asOf:session.closesAt + 7200})).toEqual(before);
    expect(ma({...live,quote:{...quote,asOf:session.closesAt}})).toEqual([session.day, 3]);
    // Without a closing print, bars fetched well after the close are complete.
    expect(ma({...live,asOf:session.closesAt + 7200})).toEqual([session.day, 3]);
  });
  it('uses chart defaults and suggested periods without silently saving indicators', () => {
    expect(entryMaChoices('EX', [], true, [2, 2]).map(({ indicator: i, source }) => [i.type, i.period, source]))
      .toEqual([['EMA', 20, '圖表預設'], ['SMA', 2, '建議均線']]);
    expect(entryMaChoices('EX', [indicator], false, [2]).map(({ indicator: i }) => i.id)).toEqual(['i']);
    expect(entryMaChoices('EX', [], false, [])).toEqual([]);
    const selected = entryMaChoices('EX', [], true, [2])[1]!.indicator;
    expect(ma(bars, session, selected)).toEqual([session.day, 3]);
  });
  it('selects prices only from visible same-stock daily rectangles or separately assigned horizontal references', () => {
    const rect = {id:'a', type:'rectangle',visible:true,symbol:'EX',scope:{timeframes:'all'},points:[{price:10},{price:20}]} as Drawing;
    const levels = [rect, {...rect,symbol:'OTHER'}, {...rect,visible:false}, {...rect,id:'b',type:'ray'} as Drawing];
    expect(drawingLevels(levels,'EX','boxBottom').map(d=>d.price)).toEqual([10]);
    expect(drawingLevels(levels,'EX','boxBreak').map(d=>d.price)).toEqual([20]);
    expect(drawingLevels(levels,'EX','priorLow').map(d=>d.id)).toEqual(['b']);
    expect(nearestLevelBelow([{price:10},{price:20},{price:30}], 25)).toBe(20);
    expect(nearestLevelBelow([{price:30}], 25)).toBeNull();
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
    const close = Date.parse('2026-12-07T05:30:00Z') / 1000;
    const completed = { day:'2026-12-07', closesAt:close };
    const after = now + 8 * 3600000;
    expect(entryQuoteState(quote.symbol,{...quote,asOf:close},after,completed)).toBe('closed');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:close+180, dataState:'delayed', regularSessionPrint:{price:100,asOf:close+180}},after,completed)).toBe('closed');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:close-1,regularSessionPrint:{price:100,asOf:close-1}},after,completed)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:close+180,dataState:'delayed'},after,completed)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,retrievedAt:after/1000},after,completed)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,quote,after,null)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:now/1000-86400},after,completed)).toBe('stale');
  });
  it('uses a completed archive close without mistaking a delayed daily bucket for a print', () => {
    const close = Date.parse('2026-12-07T05:30:00Z') / 1000;
    const completed = {day:'2026-12-07',closesAt:close};
    const daily: BarResult = {
      bars:[{time:close - 16200,open:99,high:102,low:98,close:100,volume:999}],
      source:'archive',priceBasis:'split-adjusted',session:'regular',delayed:true,adjusted:true,
      archive:{status:'archive',lastDate:completed.day},
    };
    expect(entryQuoteState(quote.symbol,{...quote,dataState:'delayed',asOf:close},now+8*3600000,completed,daily)).toBe('closed');
    expect(entryQuoteState(quote.symbol,null,now+8*3600000,completed,daily)).toBe('closed');
    expect(entryQuoteState(quote.symbol,null,now+8*3600000,completed,{...daily,sourceStale:true})).toBe('unknown');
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
  it('starts a plan from the session quote, then the confirmed close, then the last completed daily close', () => {
    const bar = {time:Date.UTC(2026,11,4,1)/1000,open:98,high:99,low:97,close:98.5,volume:1};
    const history = { bars:[bar], day:'2026-12-04' };
    const at = (q: Quote | null, when = now, completed: CompletedEntrySession | null = null) => entryReference(quote.symbol, q, when, completed, null, history);
    expect(at(quote)).toMatchObject({ price:'100', label:'即時報價', day:null });
    expect(at({...quote,dataState:'delayed'})).toMatchObject({ price:'100', label:'延遲報價' });
    // Six minutes old in the running session: still closer than the previous close, and labelled.
    expect(at({...quote,asOf:now/1000-360})).toMatchObject({ price:'100', label:'較早的報價', asOf:now/1000-360 });
    expect(at({...quote,asOf:now/1000-3*86400})).toMatchObject({ price:'98.5', day:'2026-12-04' });
    expect(at({...quote,dataState:'simulated'})).toMatchObject({ price:'98.5' });
    expect(at(null)).toMatchObject({ price:'98.5', label:'收盤價', day:'2026-12-04' });
    const close = Date.parse('2026-12-07T05:30:00Z') / 1000;
    expect(at({...quote,asOf:close,price:101},now+8*3600000,{day:'2026-12-07',closesAt:close})).toEqual({ price:'101', label:'收盤價', asOf:null, day:'2026-12-07' });
    expect(entryReference(quote.symbol, null, now, null, null, null)).toBeNull();
  });
  it('unavailable / future / wrong-symbol prints cannot establish a current quote or halt', () => {
    expect(entryQuoteState(quote.symbol,null,now)).toBe('unknown');
    expect(entryQuoteState(quote.symbol,{...quote,asOf:now/1000+1},now)).toBe('unknown');
    expect(entryQuoteState('AAPL',quote,now)).toBe('unknown');
  });
});

describe('MEXC: short side, leverage and coin sizes', () => {
  const plan = { ...size, cash: null, preferLots: false } as const;
  it('a short stop sits above the entry and mirrors the MA and breakout rules', () => {
    const short = { ...base, side: 'short', entry: '100' } as const;
    expect(resolveEntryStop({ ...short, ma: '102' })).toMatchObject({ ok: true, price: '103.53', source: 'ma' });
    expect(resolveEntryStop({ ...short, ma: '99' })).toMatchObject({ ok: false, reason: expect.stringContaining('均線之上') });
    expect(resolveEntryStop({ ...short, strategy: 'boxBreak', ma: '120', key: '101' })).toMatchObject({ price: '102.515', source: 'key' });
    expect(resolveEntryStop({ ...short, strategy: 'manual', manual: '95' })).toMatchObject({ ok: false, reason: '放空的停損價必須高於預計進場價。' });
  });
  it('a short loses when the price rises, with the 2R price and the stress test on that side', () => {
    // 5 + 0.1 + 0.105 per unit at the stop; 30 + 0.1 + 0.13 at +30%.
    expect(sizeEntry({ ...size, side: 'short', stop: '105' })).toMatchObject({ shares: '192', perShareRisk: '5.205', stressLoss: '5804.16' });
    expect(sizeEntry({ ...size, side: 'short', stop: '95' })).toBeNull();
    expect(twoRPrice('100', '105', 'unverified', 'short')).toBe('90');
    expect(twoRPrice('100', '95', 'unverified', 'short')).toBeNull();
  });
  it('leverage changes the money put in, never the size the risk allows', () => {
    expect(planEntry({ ...plan, leverage: '10' })).toMatchObject({ shares: '192', stopLoss: '997.44', notional: '19200', margin: '1920', invested: '1939.2', cappedBy: null });
    expect(planEntry({ ...plan, leverage: '10', cash: '1000' })).toMatchObject({ shares: '99', margin: '990', cappedBy: 'cash', riskShares: '192' });
    expect(planEntry({ ...plan, leverage: '0.5' })).toBeNull();
  });
  it('sizes coins in the smallest step and contracts in whole contracts', () => {
    expect(planEntry({ ...plan, step: '0.01' })).toMatchObject({ shares: '192.49' });
    expect(planEntry({ ...plan, step: '10' })).toMatchObject({ shares: '190' });
    expect([coinStep('65000'), coinStep('1.5'), coinStep('0.05'), coinStep('0.0000012'), coinStep(null)]).toEqual(['0.000001', '0.01', '1', '1', '1']);
  });
  it('adding to a position: the new average and the whole position at the stop', () => {
    const held = { side: 'long', quantity: '100', averagePrice: '80' } as const;
    // 100 × (95 − 80) − 100 × 95 × 0.1% = 1490.5 on the shares held, less the new part's loss.
    expect(addToPosition(held, { shares: '100', stopLoss: '519.5' }, '100', '95', '0.1')).toEqual({ added: '100', quantity: '200', average: '90', atStop: '971' });
    expect(addToPosition(held, null, '100', '95', '0.1')).toMatchObject({ added: '0', average: '80', atStop: '1490.5' });
    expect(addToPosition({ ...held, side: 'short' }, null, '100', '105', '0.1')).toMatchObject({ atStop: '-2510.5' });
    expect(addToPosition(held, null, '100', null, '0.1')).toBeNull();
  });
  it('warns only when the exchange would close the contract before the stop', () => {
    expect([stopBeyondLiquidation('9', '10'), stopBeyondLiquidation('8.9', '10'), stopBeyondLiquidation('50', '1')]).toEqual([true, false, false]);
  });
});
