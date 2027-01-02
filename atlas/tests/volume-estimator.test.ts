import { describe, expect, it, vi } from 'vitest';
import { calendarDateOffset, marketCalendarSnapshot, marketCalendarWindow } from './fixtures/marketCalendarWindow';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';
import { MarketCalendarStore, type CalendarSession } from '../src/market-data/MarketCalendar';
import {
  MarketSpecialDayCalendar, specialDayLabel, STANDARD_SLOTS, type EstimatorMarket, type VolumeTradingCalendar,
} from '../src/market-data/MarketSpecialDayCalendar';
import {
  ESTIMATOR_CONFIG_BY_MARKET, forecastVolume, HistoricalVolumeProfileCache, TwoALogPersistEstimator,
  type ForecastInput, type StrategyInput, type VolumeEvidence,
} from '../src/market-data/VolumeEstimator';

// Synthetic exchange schedule: weekdays plus explicit exceptions; no data, clock, or provider call is live.
const symbols = { US: 'AAPL', TW: '2330.TW' };
const epoch = (s: string) => Date.parse(s) / 1000;
const dShift = (d: string, delta: number) => new Date(Date.parse(d + 'T12:00:00Z') + delta * 86400000).toISOString().slice(0, 10);
const open = (m: EstimatorMarket, d: string) => {
  const p = getMarketProfile(symbols[m]);
  return marketDateTime(d, p.sessionOpenMinutes, p);
};
class Schedule implements VolumeTradingCalendar {
  constructor(readonly exceptions: Record<string, 'closed' | 'unknown' | number> = {}) {}
  sessionForDate(m: EstimatorMarket, date: string): CalendarSession | null | undefined {
    const e = this.exceptions[date];
    if (e === 'unknown') return undefined;
    if (e === 'closed' || [0, 6].includes(new Date(date + 'T12:00:00Z').getUTCDay())) return null;
    const n = e ?? STANDARD_SLOTS[m], t = open(m, date);
    return { open: t, close: t + 300 * n, earlyClose: n !== STANDARD_SLOTS[m] };
  }
  recentSessions(m: EstimatorMarket, d: string, count: number, closed: ReadonlySet<string>) {
    return Array.from({ length: 60 }, (_, i) => dShift(d, i - 59))
      .filter(day => !closed.has(day) && this.sessionForDate(m, day)).slice(-count);
  }
}
type Row = VolumeEvidence['bars'][number];
function series(m: EstimatorMarket, d: string, count: number, vol: number | ((i: number) => number)): Row[] {
  const start = open(m, d);
  return Array.from({ length: count }, (_, i) => ({ time: start + i * 300, volume: typeof vol === 'number' ? vol : vol(i) }));
}
function fixture(m: EstimatorMarket = 'US', d = '2025-02-12', completed = 12, calendar = new Schedule(), previous = 31):
  ForecastInput & { evidence: VolumeEvidence } {
  const n = STANDARD_SLOTS[m], dates = calendar.recentSessions(m, d, 60, new Set());
  const past = dates.filter(x => x < d).slice(-previous);
  const bars = [...past.flatMap(date => series(m, date, n, 10_000)), ...series(m, d, n, 12_000)];
  const now = open(m, d) + completed * 300;
  return { day: d, symbol: symbols[m], now, calendar,
    evidence: { symbol: symbols[m], market: m, source: m === 'TW' ? 'fugle-regular-lots' : 'yahoo-us-rth',
      asOf: now, completedThrough: now, bars } };
}
const evaluate = forecastVolume;
const withBars = (f: ReturnType<typeof fixture>, bars: Row[]) => ({ ...f, evidence: { ...f.evidence, bars } });

describe('market-wide special rules with exchange-local trading dates', () => {
  it.each([
    ['US', '2025-03-21', 'US_QUADRUPLE_WITCHING'],
    ['US', '2025-06-20', 'US_QUADRUPLE_WITCHING'],
    ['US', '2025-09-19', 'US_QUADRUPLE_WITCHING'],
    ['US', '2025-12-19', 'US_QUADRUPLE_WITCHING'],
    ['US', '2025-06-27', 'US_RUSSELL_RECONSTITUTION'],
    ['US', '2026-12-11', 'US_RUSSELL_RECONSTITUTION'],
    ['US', '2025-07-03', 'US_HALF_DAY'],
    ['US', '2025-11-28', 'US_HALF_DAY'],
    ['US', '2025-12-24', 'US_HALF_DAY'],
    ['TW', '2025-05-29', 'TW_MSCI_REBALANCE'], // next weekday is a confirmed closure
    ['TW', '2025-08-29', 'TW_MSCI_REBALANCE'], // month ends on a Sunday
    ['TW', '2025-09-19', 'TW_FTSE_REBALANCE'],
  ] as const)('%s %s: %s skips today, never calls a strategy or compares to ref', (market, date, reason) => {
    const schedule = new Schedule({ '2025-05-30': 'closed', '2025-07-03': 42, '2025-11-28': 42, '2025-12-24': 42 });
    const f = fixture(market, date, 78, schedule), estimate = vi.fn();
    const result = evaluate({ ...f, strategy: { estimate } });
    const n = schedule.sessionForDate(market, date)!.earlyClose ? 42 : STANDARD_SLOTS[market];
    expect(result).toMatchObject({status: 'special_day_skipped', statusReason: reason, estimatedFullDayVolume: null,
      vsRefRatio: null, vsRefChangePct: null, currentCumVolume: n * 12000, refDate: null, historicalProgressF: null});
    expect(specialDayLabel(reason)).not.toBe(reason);
    expect(estimate).not.toHaveBeenCalled();
  });

  it('never turns a known closure into a trading day; official full sessions supersede generic half-day rules', () => {
    expect(evaluate(fixture('US', '2026-07-03', 10, new Schedule({ '2026-07-03': 'closed' }))).status).toBe('unavailable');
    expect(evaluate(fixture('US', '2025-12-24', 20)).status).toBe('ok'); // synthetic authoritative full day
    const unknown = new Schedule({ '2025-12-24': 'unknown' });
    const late = evaluate(fixture('US', '2025-12-24', 78, unknown));
    expect(late).toMatchObject({status: 'special_day_skipped', statusReason: 'US_HALF_DAY', timeKey:'13:00', currentCumVolume: 42*12000});
    const conflicted = fixture('US','2025-12-24',78,unknown);
    expect(evaluate({...conflicted,evidence:{...conflicted.evidence,untrustedDates:[conflicted.day]}}))
      .toMatchObject({status:'special_day_skipped',statusReason:'US_HALF_DAY',timeKey:null,currentCumVolume:null,estimatedFullDayVolume:null});
    expect(evaluate({ ...fixture(), day: '2025-02-11' }).status).toBe('unavailable'); // no stale “today”
  });

  it('futures monthly settlement is opt-in; FOMC is only an info badge (including in history)', () => {
    const wed = fixture('TW', '2025-01-15', 30);
    expect(evaluate(wed).status).toBe('ok');
    expect(evaluate({ ...wed, options: {skipTwFuturesSettlement: true} }).statusReason).toBe('TW_FUTURES_SETTLEMENT');
    const opts = { fomcDecisionDates: new Set(['2025-01-29']) };
    expect(evaluate({ ...fixture('US','2025-01-29',30), options: opts })).toMatchObject({ status: 'ok', infoBadge: 'FOMC 利率決議日' });
    expect(evaluate({ ...fixture('US','2025-01-30',30), options: opts })).toMatchObject({ refDate: '2025-01-29', isRefDateRolledBack: false });
  });

  it('handles verified shortened/paused markets as of observation time, strictly below 80%; single-stock gaps are not evidence', () => {
    const f = fixture('TW','2025-01-14',20), short = (observedSlots: number, knownAt: number) =>
      evaluate({ ...f, options: {marketWideInterruptions: {TW: { [f.day]: {kind: 'short_session', observedSlots, knownAt} }}} });
    expect(short(43, f.now).statusReason).toBe('TW_ABNORMAL_SHORT_SESSION'); // 43/54
    expect(short(44, f.now).status).toBe('ok');
    expect(short(43, f.now + 1).status).toBe('ok');
    expect(evaluate({ ...f, options: {marketWideInterruptions: {TW: { [f.day]: {kind: 'suspension', knownAt: f.now} }}} }).statusReason).toBe('TW_MARKET_SUSPENSION');
    const partial = f.evidence.bars.filter(b => b.time < open('TW', f.day) + 2*300);
    expect(evaluate(withBars(f, partial)).status).toBe('early_noise');
  });

  it('supports manual overrides without reopening a physical early close, and unknown is not a holiday', () => {
    const rules = new MarketSpecialDayCalendar(new Schedule({ '2025-07-03':42, '2025-05-30':'unknown' }),
      {customSpecialDays: { US: { '2025-06-20': null, '2025-07-03': null, '2025-02-12':'手動休短盤' } }});
    expect(rules.classify('US','2025-06-20',1).kind).toBe('normal');
    expect(rules.classify('US','2025-07-03',1)).toMatchObject({reason:'US_HALF_DAY'});
    expect(rules.classify('US','2025-02-12',1)).toMatchObject({reason:'手動休短盤'});
    expect(rules.classify('TW','2025-05-29',1).kind).toBe('unknown'); // May 30 cannot be silently skipped
    expect(rules.classify('TW','2025-05-28',1).kind).toBe('normal'); // May 29 is a confirmed later session
  });
});

describe('normal history, actual denominators and geometric persistence', () => {
  it.each([
    ['TW', '2026-12-22', 45, 19, null], ['US', '2026-12-22', 56, 17, null],
    ['TW', '2027-01-04', 45, 17, null], ['US', '2027-01-04', 56, 15, null],
    ['US', '2027-01-04', 56, 14, '2026-12-30'],
  ] as const)('%s %s reaches 20 normal sessions from a %i-day feed (old limit %i, missing close: %s)',
    async (market, day, feedDays, oldCount, missingClose) => {
      const symbol = symbols[market], now = open(market, day) + 12 * 300;
      const rows = Object.entries(marketCalendarSnapshot.markets[market].sessions)
        .filter(([date]) => date >= calendarDateOffset(day, -feedDays) && date < day);
      const bars = [...rows.flatMap(([date, s]) => series(market, date,
        (s.close - s.open) / 300 - Number(date === missingClose), 20_000)), ...series(market, day, 12, 30_000)];
      const evidence: VolumeEvidence = { symbol, market, asOf: now, completedThrough: now, bars,
        source: market === 'TW' ? 'fugle-regular-lots' : 'yahoo-us-rth' };
      const run = async (days: number) => {
        const calendar = new MarketCalendarStore({ url: 'https://fixture.test/calendar',
          fetcher: async () => Response.json(marketCalendarWindow(day, days)) });
        await calendar.ensure(now * 1000);
        return evaluate({ symbol, day, now, evidence, calendar });
      };
      const previous = await run(30), expanded = await run(65);
      expect(previous.validHistoryDays).toBe(oldCount);
      if (missingClose) expect(previous.status).toBe('insufficient_liquidity');
      expect(expanded).toMatchObject({ status: 'ok', validHistoryDays: 20, densityHistoryDays: 20,
        refDate: rows.at(-1)![0], refFullDayVolume: STANDARD_SLOTS[market] * 20_000,
        currentCumVolume: 360_000, rvol20SameTime: 1.5 });
      expect(expanded.historicalProgressF).toBeCloseTo(12 / STANDARD_SLOTS[market]);
      expect(expanded.estimatedFullDayVolume).toBeGreaterThan(360_000);
    });

  it.each([
    ['US', '2025-06-23', '2025-06-18', '四巫日'],
    ['US', '2025-07-07', '2025-07-02', '半日市'],
    ['TW', '2025-06-02', '2025-05-28', 'MSCI'],
  ] as const)('uses the rolled day for BOTH prior and displayed denominator: %s %s', (m, d, ref, reason) => {
    const n = STANDARD_SLOTS[m], j = 24, median = n * 10_000, v = j * 12_000;
    const f = fixture(m, d, j, new Schedule({'2025-06-19':'closed', '2025-07-03':42, '2025-07-04':'closed', '2025-05-30':'closed'}));
    const start = open(m, ref);
    const highRef = f.evidence.bars.map(b => b.time >= start && b.time < start+n*300 ? {...b,volume:20_000} : b);
    const result = evaluate(withBars(f, highRef));
    const prior = median ** 0.75 * (2 * median) ** 0.25, F = j/n, gamma = ESTIMATOR_CONFIG_BY_MARKET[m].gamma;
    const expected = v + prior * (1-F) * (v/(prior*F)) ** (F**gamma);
    expect(result).toMatchObject({status:'ok',refDate:ref,refFullDayVolume:median*2,isRefDateRolledBack:true,
      currentCumVolume:v,validHistoryDays:20,refRollbackReason: expect.stringContaining(reason)});
    expect(result.estimatedFullDayVolume).toBeCloseTo(expected,7);
    expect(result.vsRefChangePct).toBeCloseTo((expected/(median*2)-1)*100,8);
    expect(result.vsRefSameTimeRatio).toBeCloseTo(0.6);
  });

  it('skips multiple consecutive specials, accepts fifth prior trading date but never the sixth', () => {
    const f = fixture('US', '2025-02-12', 20);
    const prev = ['2025-02-11','2025-02-10','2025-02-07','2025-02-06','2025-02-05'];
    function skip(n: number) {
      return evaluate({ ...f, options: {customSpecialDays:{US:Object.fromEntries(prev.slice(0,n).map(d=>[d,'手動調整']))}} });
    }
    expect(skip(2)).toMatchObject({refDate:'2025-02-07',isRefDateRolledBack:true,refRollbackReason:expect.stringContaining('2025-02-10')});
    expect(skip(4)).toMatchObject({refDate:'2025-02-05',status:'ok'});
    expect(skip(5)).toMatchObject({refDate:null,status:'unavailable',vsRefRatio:null,currentCumVolume:240_000,validHistoryDays:20});
  });

  it('never silently labels an older stock day as yesterday on missing/contradictory/zero or incomplete previous normal trading dates', () => {
    const f=fixture(), yesterday='2025-02-11', begin=open('US',yesterday);
    const rows=f.evidence.bars;
    const corrupt = [
      {...f,evidence:{...f.evidence,untrustedDates:[yesterday]}},
      withBars(f,rows.filter(b=>b.time!==begin)), withBars(f,rows.filter(b=>b.time<begin||b.time>=begin+78*300)),
      withBars(f,rows.map(b=>b.time>=begin&&b.time<begin+78*300?{...b,volume:0}:b)),
    ];
    for(const input of corrupt) expect(evaluate(input)).toMatchObject({refDate:null,vsRefRatio:null,status:'unavailable'});
  });

  it('retains 20 earlier TW history days but never substitutes for a quarantined previous trading day', () => {
    const f = fixture('TW', '2025-02-12', 54), start = open('TW', '2025-02-11');
    const bars = f.evidence.bars.filter(b => b.time < start || b.time >= start + 54 * 300);
    const now = f.now - 30 * 300;
    const evidence = { ...f.evidence, bars, untrustedDates: ['2025-02-11'] };
    const input = { ...f, evidence, now };
    expect(evaluate(input)).toMatchObject({status:'unavailable',validHistoryDays:20,currentCumVolume:288_000,
      refDate:null,isRefDateRolledBack:false,estimatedFullDayVolume:null,vsRefSameTimeRatio:null,vsRefChangePct:null});
    expect(evaluate({...input, options:{customSpecialDays:{TW:{'2025-02-11':'另有特殊日標記'}}}})).toMatchObject({refDate:null,validHistoryDays:20});
    expect(evaluate({...input,now:f.now})).toMatchObject({status:'post_close',validHistoryDays:20,currentCumVolume:648_000,
      estimatedFullDayVolume:648_000,refDate:null,vsRefChangePct:null});
  });

  it('backfills 20 normal dates; uses medians of per-day progress, volumes and same-time amounts separately', () => {
    const m = 'US', d='2025-02-12', f=fixture(m,d,8), n=78;
    const prior=f.calendar.recentSessions(m,d,60,new Set()).filter(x=>x<d).slice(-31);
    const special=new Set(prior.slice(-6,-3));
    const vv=(index:number, slot:number) => slot<8 ? (index % 4 + 1) * 10_000 : (index + 1) * 200;
    const bars=[...prior.flatMap((date,idx)=>series(m,date,n,i=>vv(idx,i))),...series(m,d,8,12_000)];
    const r=evaluate({...withBars(f,bars),options:{customSpecialDays:{US:Object.fromEntries([...special].map(date=>[date,'事件']))}}});
    const idxs=prior.map((date,idx)=>special.has(date)?-1:idx).filter(idx=>idx>=0).slice(-20);
    const med=(xs:number[])=>xs.sort((a,b)=>a-b).slice(9,11).reduce((a,b)=>a+b)/2;
    const cum=(i:number)=>vv(i,0)*8, total=(i:number)=>cum(i)+vv(i,9)*70;
    expect(r.validHistoryDays).toBe(20);
    expect(r.historicalProgressF).toBeCloseTo(med(idxs.map(i=>cum(i)/total(i))),12);
    expect(r.rvol20SameTime).toBeCloseTo(96_000/med(idxs.map(cum)),12);
    expect(r.vsRefSameTimeRatio).toBeCloseTo(96_000/cum(30),12);
  });

  it('cache is pre-warmable and exact: same-day corrected historical quantities invalidate even with unchanged totals', () => {
    const f=fixture(), cache=new HistoricalVolumeProfileCache(), before=open('US',f.day)-60;
    const pre=evaluate({...f,now:before,evidence:{...f.evidence,asOf:before,completedThrough:before},profileCache:cache});
    expect(pre).toMatchObject({validHistoryDays:20,status:'unavailable',currentCumVolume:null});
    const first=evaluate({...f,profileCache:cache});
    const bars=f.evidence.bars.map(b=>{
      if(b.time>=open('US',f.day))return b;
      const minute=(b.time%86400);
      if(minute===14*3600+30*60)return {...b,volume:15_000};
      if(minute===20*3600+55*60)return {...b,volume:5_000};
      return b;
    });
    const corrected=evaluate({...withBars(f,bars),profileCache:cache});
    expect(corrected.refFullDayVolume).toBe(first.refFullDayVolume);
    expect(corrected.historicalProgressF).toBeGreaterThan(first.historicalProgressF!);
    expect(corrected.estimatedFullDayVolume).not.toBe(first.estimatedFullDayVolume);
    expect(evaluate({...f,profileCache:cache})).toEqual(first);
  });
});

describe('RTH, publication cutoffs, zero volume and status gates', () => {
  it.each([
    ['2025-03-07','14:30','21:00'], ['2025-03-10','13:30','20:00'],
    ['2025-10-31','13:30','20:00'], ['2025-11-03','14:30','21:00'],
  ])('New York DST %s: filter actual UTC pre/post rows, 78 native bars end at 09:35–16:00 ET', (d, utcOpen, utcClose) => {
    const f=fixture('US',d,78), start=epoch(d+'T'+utcOpen+':00Z'), close=epoch(d+'T'+utcClose+':00Z');
    expect(open('US',d)).toBe(start);
    const wide={...withBars(f,[...f.evidence.bars,{time:start-300,volume:8_000_000},{time:close,volume:9_000_000}]),
      now:close+300};
    const last=evaluate({...wide,evidence:{...wide.evidence,asOf:close+300,completedThrough:close+300}});
    expect(last).toMatchObject({status:'post_close',timeKey:'16:00',currentCumVolume:78*12_000,estimatedFullDayVolume:78*12_000,historicalProgressF:1});
    const early=evaluate({...wide,now:start+300,evidence:{...wide.evidence,asOf:start+60*20,completedThrough:start+60*20}});
    expect(early).toMatchObject({status:'early_noise',timeKey:'09:35',currentCumVolume:12_000});
    const delayed=evaluate({...wide,now:start+60*25,evidence:{...wide.evidence,asOf:start+60*25,completedThrough:start+60*9+59}});
    expect(delayed).toMatchObject({timeKey:'09:35',currentCumVolume:12_000,delayMinutes:20});
    const notYet=evaluate({...wide,now:start+60*15,evidence:{...wide.evidence,completedThrough:start}});
    expect(notYet).toMatchObject({status:'unavailable',timeKey:null,currentCumVolume:null,estimatedFullDayVolume:null});
  });

  it('never uses a 13:30-start stock row or off-grid quote as the Taiwan close, and does not promote late partial data', () => {
    const f=fixture('TW','2025-01-14',54), start=open('TW',f.day), close=start+54*300;
    const wide=withBars(f,[...f.evidence.bars, {time:close,volume:8_500_000},{time:start+181,volume:700_000}]);
    expect(evaluate({...wide,now:close+300,evidence:{...wide.evidence,asOf:close+300,completedThrough:close+300}}))
      .toMatchObject({status:'post_close',timeKey:'13:30',currentCumVolume:648_000,estimatedFullDayVolume:648_000});
    expect(evaluate({...wide,now:close+300,evidence:{...wide.evidence,completedThrough:close-1}}))
      .toMatchObject({status:'unavailable',timeKey:'13:25',currentCumVolume:636_000,estimatedFullDayVolume:null,vsRefRatio:null});
  });

  it('uses a finite clipped, monotone profile from 0.0001 through exactly 1; explicit zero is not missing', () => {
    const f=fixture('US','2025-02-12',1), start=open('US',f.day);
    const bars=f.evidence.bars.map(b=>({...b,volume:b.time<start ? (b.time%86400 >=20*3600+55*60 ? 7_800 : 0) : 0}));
    const input=withBars(f,bars), progress:number[]=[];
    for(let j=1;j<=78;j++){
      const now=start+j*300;
      const r=evaluate({...input,now,evidence:{...input.evidence,asOf:now,completedThrough:now}});
      expect(r.currentCumVolume).toBe(0);
      expect(r.estimatedFullDayVolume).not.toBeNull();
      expect(Number.isFinite(r.estimatedFullDayVolume)).toBe(true);
      expect(r.vsRefSameTimeRatio).toBe(j===78?0:null);
      expect(r.rvol20SameTime).toBe(j===78?0:null);
      expect(r.historicalProgressF!).toBeGreaterThanOrEqual(progress.at(-1)??1e-4);
      progress.push(r.historicalProgressF!);
    }
    expect(progress[0]).toBe(1e-4);
    expect(progress.at(-1)).toBe(1);
  });

  it('refuses holes, null/negative volume, duplicates and current-day conflict; does not advance to a later bucket', () => {
    const f=fixture(), start=open('US',f.day), first=f.evidence.bars.find(b=>b.time===start)!;
    const broken=[
      withBars(f,f.evidence.bars.filter(b=>b.time!==start+300)),
      withBars(f,f.evidence.bars.map(b=>b.time===start+300?{...b,volume:null}:b)),
      withBars(f,f.evidence.bars.map(b=>b.time===start+300?{...b,volume:-1}:b)),
      withBars(f,[...f.evidence.bars,first]), {...f,evidence:{...f.evidence,untrustedDates:[f.day]}},
    ];
    for(const input of broken) expect(evaluate(input)).toMatchObject({status:'unavailable',timeKey:null,currentCumVolume:null,estimatedFullDayVolume:null});
  });

  it('TW gate is 100 lots not 100 shares; the exact inclusive threshold passes, with a caution below 400 lots', () => {
    const f=fixture('TW','2025-01-14',30), t=open('TW',f.day);
    const bars=(volume:number)=>f.evidence.bars.map(b=>{
      if(b.time>=t)return b;
      const i=(b.time%86400-3600)/300;
      return {...b,volume:Math.floor(volume/54)+(i===53?volume%54:0)};
    });
    const tooLow=evaluate(withBars(f,bars(99_999)));
    expect(tooLow).toMatchObject({status:'insufficient_liquidity',estimatedFullDayVolume:null,vsRefChangePct:null,currentCumVolume:360000});
    expect(tooLow.rvol20SameTime).not.toBeNull();
    expect(evaluate(withBars(f,bars(100_000)))).toMatchObject({status:'ok',lowDensityWarning:true});
    expect(evaluate(withBars(f,bars(399_999)))).toMatchObject({status:'ok',lowDensityWarning:true});
    expect(evaluate(withBars(f,bars(400_000)))).toMatchObject({status:'ok',lowDensityWarning:false});
  });

  it('US density is a configurable soft warning, TW hard; low historical counts/volumes take priority over halt', () => {
    for(const m of ['TW','US'] as const){
      const f=fixture(m,'2025-01-14',24), start=open(m,f.day);
      const bars=f.evidence.bars.map(b=>b.time<start ? {...b,volume:(b.time/300)%2 ? 30_000 : 0}:b);
      const g=withBars(f,bars);
      // Half the intervals is the inclusive TW minimum; one third is refused there and only cautioned in the US.
      expect(evaluate(g)).toMatchObject({activeBarRatio:0.5,status:'ok',lowDensityWarning:true});
      const third=evaluate(withBars(f,f.evidence.bars.map(b=>b.time<start ? {...b,volume:(b.time/300)%3 ? 0 : 30_000}:b)));
      expect(third).toMatchObject({status:m==='US'?'ok':'insufficient_liquidity',lowDensityWarning:true});
      expect(third.activeBarRatio).toBeCloseTo(1/3,12);
      expect(evaluate({...g,options:{config:{enforceMinActiveBarRatio:true,minActiveBarRatio:0.7}}}).status).toBe('insufficient_liquidity');
    }
    const f=fixture('TW','2025-01-14',30,new Schedule(),14);
    expect(evaluate({...f,haltedOrLocked:true})).toMatchObject({status:'insufficient_liquidity',validHistoryDays:14});
    expect(evaluate(fixture('TW','2025-01-14',30,new Schedule(),15))).toMatchObject({status:'ok',validHistoryDays:15});
    expect(evaluate({...fixture('US','2025-02-12',6),haltedOrLocked:true})).toMatchObject({status:'trading_halted_or_locked',estimatedFullDayVolume:null,vsRefChangePct:null});
    const h=fixture('TW','2025-01-14',10);
    expect(evaluate({...withBars(h,h.evidence.bars.filter(b=>b.time<open('TW',h.day))),haltedOrLocked:true}))
      .toMatchObject({status:'trading_halted_or_locked',currentCumVolume:null,timeKey:null});
  });

  it('measures confirmed positive-slot density on recent represented normals, not the older full days used to backfill F', () => {
    const f = fixture('TW','2025-01-14',30,new Schedule(),40);
    const normal = f.calendar.recentSessions('TW', f.day, 60, new Set()).filter(d =>
      d < f.day && new MarketSpecialDayCalendar(f.calendar).classify('TW',d,f.now).kind === 'normal');
    const sparse = new Set(normal.slice(-11,-1).map(d=>open('TW',d))); // ten recent native sessions supply exactly one slot
    const absent = open('TW',normal.at(-12)!); // no observation: neither a 0-volume day nor a market closure
    const bars = f.evidence.bars.filter(b => {
      const start = Math.floor(b.time/86400)*86400+3600;
      return start !== absent && (!sparse.has(start) || b.time===start);
    });
    const r=evaluate(withBars(f,bars));
    expect(r).toMatchObject({status:'ok', lowDensityWarning:true, validHistoryDays:20, densityHistoryDays:20,
      refDate:normal.at(-1), refFullDayVolume:540_000, rvol20SameTime:1.2});
    expect(evaluate({...withBars(f,bars),options:{config:{minActiveBarRatio:0.7}}}))
      .toMatchObject({status:'insufficient_liquidity', estimatedFullDayVolume:null, rvol20SameTime:1.2});
    expect(r.activeBarRatio).toBeCloseTo((10*54+10)/(20*54),12);
  });

  it('post-close actuals outrank liquidity/halt only when all slots are complete; missing ref never becomes ratio zero', () => {
    const f=fixture('US','2025-02-12',78,new Schedule(),1), result=evaluate({...f,haltedOrLocked:true});
    expect(result).toMatchObject({status:'post_close',currentCumVolume:936000,estimatedFullDayVolume:936000,vsRefRatio:1.2,validHistoryDays:1});
    expect(evaluate({...f,evidence:{...f.evidence,untrustedDates:['2025-02-11']}}))
      .toMatchObject({status:'post_close',estimatedFullDayVolume:936000,refFullDayVolume:null,vsRefChangePct:null});
  });

  it('keeps separately verified current volume during a same-source history outage, not a fake liquidity classification', () => {
    const f=fixture('TW','2025-01-14',30), profileCache=new HistoricalVolumeProfileCache();
    expect(evaluate({...f,profileCache}).status).toBe('ok');
    const unavailable = {...f.evidence,historyUnavailable:true};
    expect(evaluate({...f,evidence:unavailable,profileCache})).toMatchObject({
      status:'unavailable', statusReason:expect.stringContaining('歷史正式盤 5 分 K 暫時無法驗證'),
      source:'fugle-regular-lots',timeKey:'11:30',currentCumVolume:360_000,
      historicalProgressF:null,refDate:null,rvol20SameTime:null,estimatedFullDayVolume:null,activeBarRatio:null,
    });
    const close = fixture('TW','2025-01-14',54);
    expect(evaluate({...close,evidence:{...close.evidence,historyUnavailable:true},profileCache})).toMatchObject({
      status:'post_close',statusReason:expect.stringContaining('歷史正式盤 5 分 K 暫時無法驗證'),
      timeKey:'13:30', currentCumVolume:648_000,estimatedFullDayVolume:648_000,
      refFullDayVolume:null,vsRefRatio:null,vsRefChangePct:null,
    });
    expect(evaluate({...close,evidence:{...close.evidence,completedThrough:close.now-300,historyUnavailable:true}}))
      .toMatchObject({status:'unavailable',timeKey:'13:25',currentCumVolume:636_000,estimatedFullDayVolume:null});
    expect(evaluate({...f,profileCache})).toMatchObject({status:'ok',validHistoryDays:20});
  });

  it('early clock and F < 8% independently warn; guard unavailable/wrong scope without reference leakage', () => {
    expect(evaluate(fixture('TW','2025-01-14',2)).status).toBe('early_noise');
    expect(evaluate(fixture('US','2025-02-12',5)).status).toBe('early_noise'); // 09:55 but historical F < 8%
    expect(evaluate(fixture('US','2025-02-12',7)).status).toBe('ok');
    const f=fixture();
    expect(evaluate({...f,evidence:{...f.evidence,symbol:'MSFT'}})).toMatchObject({status:'unavailable',source:null,currentCumVolume:null});
    expect(evaluate({...f,evidence:{...f.evidence,source:'fugle-regular-lots'}}).estimatedFullDayVolume).toBeNull();
    expect(evaluate({...f,evidence:null,unavailableReason:'權限不符'})).toMatchObject({status:'unavailable',statusReason:'權限不符'});
    expect(evaluate({...fixture('TW','2025-09-19'),evidence:null})).toMatchObject({status:'special_day_skipped',statusReason:'TW_FTSE_REBALANCE'});
  });

  it('strategy slot is injectable, never lets invalid estimates through, native estimator clips R and both prior bounds', () => {
    const f=fixture(), run=(value:number|null)=>evaluate({...f,strategy:{estimate:()=>value}});
    expect(run(314_159).estimatedFullDayVolume).toBe(314_159);
    for(const value of [0,-1,NaN,Infinity,null])expect(run(value).estimatedFullDayVolume).toBeNull();
    const s=new TwoALogPersistEstimator(), base:StrategyInput={market:'US',slot:5,currentCumVolume:100,refFullDayVolume:150,
      medianDailyVolume:150,historicalProgressF:0.25,gamma:0.5,eta:0.25};
    for(const ref of [1,150,10000])for(const current of [0,50,1e9]){
      const p=150**0.75*Math.min(450,Math.max(75,ref))**0.25;
      const expected=current+p*0.75*Math.min(15,Math.max(0.1,current/(p*.25)))**.5;
      const v=s.estimate({...base,refFullDayVolume:ref,currentCumVolume:current})!;
      expect(v).toBeCloseTo(expected,5);
      expect(v).toBeGreaterThanOrEqual(current);
    }
    expect(s.estimate({...base,refFullDayVolume:0})).toBeNull();
  });
});

describe('US daily-candle anchor over the very same prior normal sessions', () => {
  const make = (n = 12) => {
    const f = fixture('US', '2025-02-12', n);
    const dates = f.calendar.recentSessions('US', f.day, 60, new Set()).filter(d => d < f.day).slice(-20);
    // median daily 1.5x the equal 5m sum, with a baseline at 2x.
    const totals = Object.fromEntries(dates.map(d => [d, 1_170_000]));
    totals[dates.at(-1)!] = 1_560_000;
    return {f, dates, totals, calc: (dailyTotals: Record<string, number>) => evaluate({...f, evidence: {...f.evidence, dailyTotals}})};
  };
  it('uses daily median and reference only for the model, not progress or same-time volume', () => {
    const {f, totals, calc} = make(), raw = evaluate(f);
    const r = calc({...totals, [f.day]: 80_000_000, '2099-12-31': 90_000_000});
    expect(r.dailyCalibration).toEqual({factor: 1.5, days: 20});
    expect(r.currentCumVolume).toBe(144_000);
    expect(r.refFullDayVolume).toBe(1_560_000);
    expect(r.historicalProgressF).toBe(raw.historicalProgressF);
    expect(r.rvol20SameTime).toBe(raw.rvol20SameTime);
    expect(r.vsRefSameTimeRatio).toBe(raw.vsRefSameTimeRatio);
    const progress = 12/78, prior = 1_170_000 ** 0.75 * 1_560_000 ** 0.25;
    const expected = 216_000 + prior*(1-progress)*(216_000/(progress*prior))**(progress**0.5);
    expect(r.estimatedFullDayVolume).toBeCloseTo(expected, 7);
    expect(r.vsRefRatio).toBeCloseTo(expected / 1_560_000, 12);
  });
  it('requires 15 usable pairs after filtering; exact triple and one-third fail, especially on the baseline', () => {
    const {f, totals, dates, calc} = make(), raw = evaluate(f);
    const last15 = Object.fromEntries(dates.slice(-15).map(d => [d, totals[d]]));
    expect(calc(last15).dailyCalibration?.days).toBe(15);
    expect(calc({...last15, [dates.at(-2)!]: 3*1_170_000})).toEqual(raw);
    expect(calc({...totals, [dates.at(-1)!]: 1_170_000 / 3})).toEqual(raw);
    expect(calc({...totals, [dates.at(-2)!]: 3*1_170_000}).dailyCalibration?.days).toBe(19);
    const missing = {...totals}; delete missing[dates.at(-1)!];
    expect(calc(missing)).toEqual(raw);
  });
  it('preserves raw Taiwan and NDX output, even with supplied daily totals', () => {
    for (const market of ['TW','US'] as const) {
      const f = fixture(market);
      if (market === 'US') { f.symbol = '^NDX'; f.evidence.symbol = '^NDX'; }
      const totals = Object.fromEntries(f.calendar.recentSessions(market, f.day,60,new Set()).map(d=>[d,1_170_000]));
      expect(evaluate({...f, evidence:{...f.evidence,dailyTotals:totals}})).toEqual(evaluate(f));
    }
  });
});
