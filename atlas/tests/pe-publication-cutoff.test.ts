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
