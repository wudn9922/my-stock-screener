import { describe, expect, it } from 'vitest';
import calendarFixture from './fixtures/market-calendar.json';
import { peObservationTime } from '../src/chart/PePaneData';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildEpsPeriods, buildPeRiver, dateToSec, peAtPrices } from '../src/fundamentals/peRiver';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { getMarketProfile } from '../src/market-data/MarketProfile';

const tick = (s: string) => Date.parse(s) / 1000;
const quarters = Array.from({ length: 15 }, (_, i) =>
  new Date(Date.UTC(2023, 3 * i + 3, 0)).toISOString().slice(0, 10));
const h = (filed: string, at?: string, secEnd?: string) => {
  const result = parseFinancials({
    version: 1, symbol: 'AAPL', market: 'US', currency: 'USD',
    quarterly: {
      end: quarters, fq: quarters.map((_d, i) => i % 4 + 1), src: quarters.map(() => 'sec'),
      ...(secEnd ? { secEnd: [...quarters.slice(0, -1), secEnd] } : {}),
      epsQuality: quarters.map((_d, i) => i === quarters.length - 1
        ? { epsDiluted: 'A', epsDilutedFiled: filed, epsDilutedFiledAt: at } : null),
      values: { epsDiluted: quarters.map((_d, i) => i === quarters.length - 1 ? 8 : 1) },
    },
    split: { adjusted: true, events: [] },
  });
  if (result.status !== 'ok') throw new Error(result.status);
  return result.data;
};
const price = (history: ReturnType<typeof h>, time: number, observedAt: number) => {
  const points = peAtPrices(history, [{ time, observedAt, close: 40 }], 'split-adjusted');
  if (points.status !== 'ok') throw new Error(points.message);
  return points.points[0]!.pe;
};

describe('SEC publication cutoffs for historical US P/E', () => {
  it.each(['2026-10-08-invalid', '2026-10-08T00:00:00Z', '2026-10-08\n'])('rejects malformed date-only evidence (%s) and retains the SEC delay', (invalid) => {
    expect(buildEpsPeriods(h(invalid)).quarters.at(-1)?.availSec).toBe(dateToSec('2026-11-14'));
  });

  it('falls back to the fiscal join date when the actual period-end field is malformed', () => {
    expect(buildEpsPeriods(h('unknown', undefined, '2026-10-04-garbage')).quarters.at(-1)?.end).toBe('2026-09-30');
  });

  it('never prices a shortened US daily close with an EPS release after the real close', async () => {
    const profile = getMarketProfile('AAPL');
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const bar = dateToSec('2026-11-27');
    const asOf = tick('2026-11-30T21:00:00Z');
    await calendar.ensure(tick('2026-11-27T18:05:00Z') * 1000);
    const actualClose = peObservationTime(bar, '1D', profile, asOf, calendar);
    expect(actualClose).toBe(tick('2026-11-27T18:00:00Z'));
    const history = h('2026-11-27', '2026-11-27T14:00:00-05:00');
    expect(price(history, bar, actualClose)).toBe(10);
    expect(price(h('2026-11-27', '2026-11-27T12:00:00-05:00'), bar, actualClose)).toBeCloseTo(40 / 11);
    // An unavailable calendar must not manufacture a later closing time.
    expect(peObservationTime(bar, '1D', profile, asOf)).toBe(bar);
    expect(price(history, bar, peObservationTime(bar, '1D', profile, asOf))).toBe(10);
  });

  it('uses a known Thursday date-only filing at the next regular Friday weekly close', async () => {
    const history = h('2026-12-10');
    const first = dateToSec('2023-04-03'), last = dateToSec('2026-12-07');
    const bars = Array.from({ length: (last - first) / (7 * 86400) + 1 }, (_, i) => ({ time: first + i * 7 * 86400, close: 40 }));
    const fridayClose = tick('2026-12-11T21:00:00Z');
    expect(price(history, last, fridayClose)).toBeCloseTo(40 / 11);
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const asOfSec = tick('2026-12-14T21:00:00Z');
    await calendar.ensure(asOfSec * 1000);
    const river = buildPeRiver(history, bars, { asOfSec, priceBasis: 'split-adjusted', calendar });
    if (river.status !== 'ok') throw new Error(river.message);
    expect(river.model.points.at(-1)?.eps).toBe(11);
    const unknownClose = buildPeRiver(history, bars, { asOfSec, priceBasis: 'split-adjusted' });
    expect(unknownClose.status === 'ok' && unknownClose.model.points.at(-1)?.eps).toBe(4);
  });

  it('ends a holiday week on the verified Thursday shortened close, and never after the price snapshot', async () => {
    const profile = getMarketProfile('AAPL');
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const bar = dateToSec('2026-12-21');
    const asOf = tick('2026-12-28T21:00:00Z');
    await calendar.ensure(asOf * 1000);
    const close = peObservationTime(bar, '1W', profile, asOf, calendar);
    expect(close).toBe(tick('2026-12-24T18:00:00Z'));
    expect(price(h('2026-12-24', '2026-12-24T14:00:00-05:00'), bar, close)).toBe(10);
    const snapshot = tick('2026-12-23T17:00:00Z');
    expect(peObservationTime(bar, '1W', profile, snapshot, calendar)).toBe(snapshot);
    expect(Number.isNaN(peObservationTime(dateToSec('2026-12-25'), '1D', profile, asOf, calendar))).toBe(true);
  });
});

describe('SEC filing receipts date the newest quarter', () => {
  // AVGO on 2026-12-22: the 10-K of 2026-12-16 is on file, but Q4 has no filing date of its own.
  const receipt = { cik: '0001730168', accession: '0001730168-26-000094', filed: '2026-12-16', start: '2025-11-03', end: '2026-11-01', form: '10-K' };
  const ends = ['2025-02-02', '2025-05-04', '2025-08-03', '2025-11-02', '2026-02-01', '2026-05-03', '2026-08-02', '2026-11-01'];
  const eps = [1.14, 1.03, 0.85, 1.75, 1.5, 1.91, 2.68, 3.22];
  const avgo = (filing: object | null = receipt, last: object | null = null, value: number | null = 3.22) => {
    const result = parseFinancials({
      version: 1, symbol: 'AVGO', market: 'US', currency: 'USD', split: { adjusted: true, events: [] },
      annual: { end: ['2025-11-02', '2026-11-01'], fy: [2025, 2026], src: ['sec', 'sec'], epsFiling: [null, filing], values: { epsDiluted: [4.77, 9.31] } },
      quarterly: {
        end: ends, fy: [2025, 2025, 2025, 2025, 2026, 2026, 2026, 2026], fq: [1, 2, 3, 4, 1, 2, 3, 4], src: ends.map(() => 'sec'),
        epsQuality: [...Array<null>(7).fill(null), last], values: { epsDiluted: [...eps.slice(0, -1), value] },
      },
    });
    if (result.status !== 'ok') throw new Error(result.status);
    return result.data;
  };
  const river = (history: ReturnType<typeof avgo>, asOfSec = tick('2026-12-21T21:00:00Z')) => {
    const first = dateToSec('2026-01-05');
    const bars = Array.from({ length: 51 }, (_, i) => ({ time: first + i * 7 * 86400, close: 399.79 }))
      .map(bar => ({ ...bar, observedAt: bar.time + 4 * 86400 + 21 * 3600 })).filter(bar => bar.time <= asOfSec);
    const result = buildPeRiver(history, bars, { asOfSec, priceBasis: 'split-adjusted' });
    if (result.status !== 'ok') throw new Error(result.message);
    return result.model;
  };

  it('counts the Q4 from the day after its 10-K, not 90 days after the year end', () => {
    const model = river(avgo());
    expect(model.current).toMatchObject({ basis: 'ttm', epsPeriodEnd: '2026-11-01' });
    expect(model.current!.eps).toBeCloseTo(9.31, 6);
    expect(model.current!.pe).toBeCloseTo(42.9, 1);
    expect(model.pendingQuarter).toBeNull();
    const quarter = buildEpsPeriods(avgo()).quarters.at(-1)!;
    expect(quarter.availSec).toBe(tick('2026-12-17T05:00:00Z'));
    // The weeks before the filing keep the EPS known then.
    expect(model.points.at(-3)?.eps).toBeCloseTo(7.84, 6);
  });

  it.each([
    ['none', null], ['another year', { ...receipt, end: '2025-11-02' }], ['before the period end', { ...receipt, filed: '2026-10-30' }],
    ['a comparative column a year later', { ...receipt, filed: '2027-12-15' }], ['no accession', { ...receipt, accession: '' }],
    ['an 8-K', { ...receipt, form: '8-K' }],
  ])('keeps the 90-day delay without a usable receipt (%s) and says so', (_name, filing) => {
    const model = river(avgo(filing));
    expect(model.current!.pe).toBeCloseTo(51, 1);
    expect(model.pendingQuarter).toEqual({ end: '2026-11-01', reason: 'undated' });
  });

  it('still leaves out a quarter whose EPS grade is rejected, even with a receipt (AAPL: grade C)', () => {
    const evidence = { epsDiluted: 'C', epsDilutedFiled: '2026-12-16', epsDilutedEnd: '2026-10-31' };
    const model = river(avgo(receipt, evidence));
    expect(model.current!.eps).toBeCloseTo(7.84, 6);
    expect(model.pendingQuarter).toEqual({ end: '2026-10-31', reason: 'quality' });
  });

  it('names a missing EPS and a release after the last price', () => {
    expect(river(avgo(receipt, null, null)).pendingQuarter?.reason).toBe('missing');
    expect(river(avgo(), tick('2026-12-16T21:00:00Z')).pendingQuarter?.reason).toBe('after-close');
  });
});
