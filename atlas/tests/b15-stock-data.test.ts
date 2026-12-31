import { expect, it } from 'vitest';
import { getPeFigures } from '../src/fundamentals/peFigures';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import type { Valuation } from '../src/fundamentals/ValuationProvider';
import { marketTimeOptions } from '../src/chart/MarketTimeLabels';
import { TickMarkType, type UTCTimestamp } from 'lightweight-charts';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { archivedTaiwanClose, archiveHasLatestClose, newestStockQuote, waitingForStockClose } from '../src/market-data/stockClosingQuote';
import { chartVolumeScope } from '../src/market-data/chartVolumeScope';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';

const date = '2026-12-15', day = '2026-12-14';
const close = Date.parse(`${date}T13:30:00+08:00`) / 1000;
const tw = getMarketProfile('2603.TW');
const proof = (asOf: number): Quote => ({ symbol: '2603.TW', asOf, price: 247, change: -4.5, changePercent: -1.79 });
const valuation = (symbol: string): Valuation => ({ symbol, market: symbol.endsWith('.TW') ? 'TW' : 'US',
  epsAnnual: 31.68, epsTtm: 36.72, fiscalYear: 2025, exchangePeTtm: 6.85, asOf: day, source: 'TWSE', basis: 'basic' });
const fixture = (market: 'TW' | 'US') => {
  const symbol = market === 'TW' ? '2603.TW' : 'AAPL';
  const parsed = parseFinancials({ version: 1, symbol, market, currency: market === 'TW' ? 'TWD' : 'USD',
    checkedAt: '2026-11-21', split: { adjusted: false, events: [] }, annual: { end: ['2026-09-30'], fy: [2026], src: ['yahoo'], values: {epsDiluted: [8.98]} },
    quarterly: market === 'TW' ? { end: ['2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30'],
      fy: [2025,2026,2026,2026], fq: [4,1,2,3], src: Array(4).fill('finmind'), values: {epsBasic: [3.94,3.84,7.41,21.53]} }
      : { end: ['2025-12-27','2026-03-28','2026-06-27','2026-09-30'], fy: Array(4).fill(2026), fq: [1,2,3,4],
        src: ['sec','sec','sec','yahoo'], values:{epsDiluted:[2.84,2.01,2.02,2.10]}, epsQuality: [null,null,null,
          { epsDiluted: 'C', epsDilutedEnd: '2026-09-26', epsDilutedFiled: '2026-11-02', epsDilutedSource: 'SEC 8-K EX-99.1' }] },
  });
  if (parsed.status !== 'ok') throw Error(parsed.message);
  return parsed.data;
};

it('uses 247 and four actual EPS observations, not a 6.85 yesterday snapshot', async () => {
  const record = valuation('2603.TW');
  const figures = await getPeFigures(record.symbol, 247, async () => record, { priceDay: date, history: fixture('TW') });
  expect(figures.peTtm).toBe(6.73);
  expect(figures.ttmExplanation).toContain('EPS 36.72');
  expect(figures.ttmExplanation).toContain('基本 EPS');
  expect(figures.ttmExplanation).toContain('股價資料日 2026-12-15');
  expect(figures.ttmExplanation).toContain('2025-12-31、2026-03-31、2026-06-30、2026-09-30');
  const noHistory = await getPeFigures(record.symbol, 247, async () => record, { priceDay: date, history: null });
  expect(noHistory).toMatchObject({ peTtm: 6.85, ttmExplanation: expect.stringContaining('未用當日股價重算') });
});

it('uses the actual SEC 8.98 diluted full-year AAPL denominator after proving its four dates, never vendor 8.82', async () => {
  const record: Valuation = { ...valuation('AAPL'), epsAnnual: 8.99, epsTtm: 8.82, annualPeriodEnd: '2026-09-30', fiscalYear: 2026, exchangePeTtm: null, source: 'Yahoo Finance', basis: 'diluted' };
  const history = fixture('US');
  const figures = await getPeFigures('AAPL', 332.87, async () => record, { priceDay: date, history });
  expect(figures.pe).toBe(37.07);
  expect(figures.peTtm).toBe(figures.pe);
  expect(figures.annualExplanation).toContain('稀釋 EPS $8.98，基本 $9.01');
  expect(figures.annualExplanation).toContain('年度期末 2026-09-26');
  expect(figures.annualExplanation).not.toContain('年度期末 2026-09-30');
  expect(figures.annualExplanation).toContain('$8.97');
  expect(figures.ttmExplanation).toContain('2026-09-26');
  for (const priceDay of ['2026-12-24', '2026-12-28', '2027-02-01']) {
    const same = await getPeFigures('AAPL', 332.87, async () => record, { priceDay, history });
    expect(same.peTtm).toBe(same.pe);
    expect(same.ttmExplanation).toContain('EPS 8.98');
  }
  const next = structuredClone(history);
  const q = next.quarterly;
  q.end.push('2026-12-26'); q.fy.push(2027); q.fq.push(1); q.src.push('sec');
  q.values.epsDiluted.push(2.9); q.epsQuality!.push(null);
  const undated = await getPeFigures('AAPL', 332.87, async () => record, { priceDay: '2027-01-27', history: next });
  expect(undated.ttmExplanation).toContain('EPS 8.98');
  q.epsQuality![4] = { epsDilutedFiled: '2027-01-28' };
  const notPublic = await getPeFigures('AAPL', 332.87, async () => record, { priceDay: '2027-01-27', history: next });
  const published = await getPeFigures('AAPL', 332.87, async () => record, { priceDay: '2027-01-28', history: next });
  expect(notPublic.ttmExplanation).toContain('EPS 8.98');
  expect(published.ttmExplanation).toContain('EPS 9.03');
  expect(published.peTtm).not.toBe(published.pe);
  const differentPeriod = await getPeFigures('AAPL', 332.87, async () => ({ ...record, annualPeriodEnd: '2026-06-27' }), { priceDay: date, history });
  expect(differentPeriod.peTtm).not.toBe(differentPeriod.pe);
  const earlier = await getPeFigures('AAPL', 332.87, async () => record, { priceDay: '2026-10-01', history });
  expect(earlier.ttmExplanation).toContain('未證明四季期間');
});

it('chooses the latest trade and holds the previous close on a verified post-close session only', () => {
  expect(newestStockQuote(proof(close - 86400), proof(close))?.asOf).toBe(close);
  expect(waitingForStockClose(proof(close - 86400), tw, close + 100)).toBe(true);
  expect(waitingForStockClose(proof(close), tw, close + 100)).toBe(false);
  expect(waitingForStockClose({ ...proof(close), dailyBucketTime: true }, tw, close + 100)).toBe(true);
  expect(waitingForStockClose(proof(close + 60), tw, close + 100)).toBe(true);
  expect(newestStockQuote(proof(close + 60), proof(close), close)?.asOf).toBe(close);
  expect(waitingForStockClose(proof(close - 86400), tw, close + 100, null)).toBe(false);
});

it('accepts the closing auction at its matched second, not only at 13:30:00', () => {
  // 2026-12-31: Yahoo stamped 2330 at 13:30:06 and no sampled stock later than 13:30:40.
  for (const second of [1, 6, 40]) expect(waitingForStockClose(proof(close + second), tw, close + 3600)).toBe(false);
  expect(waitingForStockClose(proof(close - 1), tw, close + 3600)).toBe(true);
  expect(waitingForStockClose({ ...proof(close + 6), dailyBucketTime: true }, tw, close + 3600)).toBe(true);
});

it('settles a stock without an auction trade only on the official row of that session', () => {
  const bar = { time: Date.parse(date + 'T00:00:00Z') / 1000, open: 250, high: 251, low: 246, close: 247, volume: 9000 };
  const series = (lastDate: string, status: 'live' | 'split' = 'live', price = 247) => ({ archive: { lastDate, status }, bars: [{ ...bar, close: price }] });
  const early = proof(close - 1380);
  expect(archivedTaiwanClose(series(date), early, tw)).toBe(true);
  expect(archivedTaiwanClose(series(day), early, tw)).toBe(false);
  expect(archivedTaiwanClose(series(date, 'split'), early, tw)).toBe(false);
  expect(archivedTaiwanClose(series(date, 'live', 247.5), early, tw)).toBe(false);
  expect(archivedTaiwanClose(series(date), proof(close - 86400), tw)).toBe(false);
  expect(archivedTaiwanClose({ bars: [bar] }, early, tw)).toBe(false);
});

it('needs no quote warning only when the archived row is the latest finished session', () => {
  const at = (stamp: string) => Date.parse(stamp + '+08:00') / 1000;
  const sessions = Object.fromEntries([day, date, '2026-12-16'].map(d => [d, { open: at(d + 'T09:00:00'), close: at(d + 'T13:30:00'), earlyClose: false }]));
  const calendar = { recentSessions: (_: string, today: string, count: number) => Object.keys(sessions).filter(d => d <= today).slice(-count),
    sessionForDate: (_: string, d: string) => sessions[d] ?? null } as unknown as Parameters<typeof archiveHasLatestClose>[3];
  const latest = (lastDate: string, stamp: string) => archiveHasLatestClose(lastDate, tw, at(stamp), calendar);
  expect(latest(date, `${date}T20:00:00`)).toBe(true);
  expect(latest(date, '2026-12-16T08:30:00')).toBe(true); // before the next open
  expect(latest(date, '2026-12-16T09:30:00')).toBe(false); // trading: a live quote is missing
  expect(latest(date, '2026-12-16T14:00:00')).toBe(false); // a newer close exists
  expect(latest(day, `${date}T20:00:00`)).toBe(false);
  expect(archiveHasLatestClose(date, tw, at(`${date}T20:00:00`), { ...calendar!, recentSessions: () => [] })).toBe(false);
});

it('names regular-lot scope only for verified Fugle intraday, and never calls unverified US volumes consolidated', () => {
  const bars = { source: 'Yahoo Finance', session: 'regular', dataState: 'delayed', bars: [] } as unknown as BarResult;
  expect(chartVolumeScope(bars, '2603.TW', close)).toContain('未驗證');
  expect(chartVolumeScope({ ...bars, realtime: { kind: 'fugle', observedAt: close, formingAt: null, crossVerified: true, comparableShares: false } }, '2603.TW', close)).toContain('不含零股');
  expect(chartVolumeScope(bars, 'AAPL', close)).toContain('未能驗證為主要市場或全美合併');
  expect(chartVolumeScope(bars, '^TWII', close)).toBeNull();
});

it('uses a date instead of an isolated day-number at five-minute session boundaries', () => {
  const f = marketTimeOptions(tw, '5m').timeScale?.tickMarkFormatter;
  if (typeof f !== 'function') throw new Error('missing five-minute time-axis formatter');
  expect(f((Date.parse('2026-12-16T09:00:00+08:00') / 1000) as UTCTimestamp, TickMarkType.DayOfMonth, 'zh-TW')).toBe('12/16');
  expect(f(close as UTCTimestamp, TickMarkType.Time, 'zh-TW')).toBe('13:30');
});
