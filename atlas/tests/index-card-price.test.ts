import { describe, expect, it, vi } from 'vitest';
import { archivedIndexCardPrice, indexCardPrice } from '../src/pages/indexCardPrice';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import type { LiveDaily } from '../src/market-data/LiveQuotes';
import { marketCalendar } from '../src/market-data/MarketCalendar';

describe('completed market index card close', () => {
  for (const [symbol, previous, close] of [['^TWII', 36102.06, 36866.52], ['^TWOII', 280.77, 290.92], ['^GSPC', 6984.58, 6893.46]] as const) {
    const market = getMarketProfile(symbol);
    const now = Date.parse('2026-12-18T03:00:00Z') / 1000;
    const bar = (date: string, value: number) => ({ time: marketDateTime(date, market.sessionOpenMinutes, market),
      open: value, high: value, low: value, close: value, volume: 1 });
    const bars = [bar('2026-12-15', previous), bar('2026-12-16', close), bar('2026-12-17', 42)];
    const archive = { status: 'live', lastDate: '2026-12-16' } as const;
    const daily: BarResult = { bars, market, archive, source: 'fixture', session: 'regular', delayed: false, adjusted: false };
    it(`${symbol}: uses the last completed archive day and prior close, not a newer forming bar or old daily report`, () => {
      expect(archivedIndexCardPrice(symbol, '2026-12-15', daily, undefined, now)).toMatchObject({
        close, changePct: (close / previous - 1) * 100, day: '2026-12-16',
      });
      expect(archivedIndexCardPrice(symbol, '2026-12-17', daily, undefined, now)).toBeNull();
      expect(archivedIndexCardPrice(symbol, null, { ...daily, archive: { ...archive, status: 'split' } }, undefined, now)).toBeNull();
    });
    it(`${symbol}: retains a newer valid quote but ignores older quotes and impossible timestamps`, () => {
      const quote: LiveDaily = { symbol, bars, retrievedAt: now,
        quote: { symbol, asOf: bars[2]!.time, price: 42, change: -1, changePercent: -1 } };
      expect(archivedIndexCardPrice(symbol, null, daily, quote, now)).toBeNull();
      for (const stamp of [bars[0]!.time, now + 1]) {
        expect(archivedIndexCardPrice(symbol, null, daily, { ...quote, quote: { ...quote.quote!, asOf: stamp } }, now)?.close).toBe(close);
      }
    });
  }
});

describe('market card data day, independent of the summary and the request date', () => {
  const time = (iso: string) => Date.parse(iso) / 1000;
  const now = time('2026-12-22T05:00:00Z'); // 13:00 Taipei, 00:00 New York
  const report = { symbol: '^GSPC', close: 100, changePct: -2, asOf: '2026-12-18' };
  const bars = ['2026-12-18', '2026-12-21'].map((day, i) => ({ time: time(day + 'T14:30:00Z'),
    open: 98 + 10 * i, high: 102 + 10 * i, low: 97 + 10 * i, close: 100 + 10 * i, volume: 1000 }));
  const packet: LiveDaily = { symbol: '^GSPC', bars, retrievedAt: now };
  it('shows a later completed daily pair from the existing feed even if no print is available', () => {
    expect(indexCardPrice(report, null, packet, now)).toMatchObject({ day: '2026-12-21', close: 110,
      observation: '收盤 12/21（來源：延遲日 K）' });
    expect(indexCardPrice(report, null, packet, now).changePct).toBeCloseTo(10);
    // 02Z on the 22nd is still the 21st in New York: this packet has no final-print evidence.
    expect(indexCardPrice(report, null, { ...packet, retrievedAt: time('2026-12-22T02:00:00Z') }, now))
      .toMatchObject({ day: '2026-12-18', close: 100, changePct: -2 });
    expect(indexCardPrice(report, null, undefined, now)).toMatchObject({ close: 100, observation: '報告資料日 2026/12/18' });
  });
  it('requires a matching print at a published US early close, not a guessed regular end', () => {
    const day = '2026-11-27', end = time(day + 'T18:00:00Z'), received = end + 60;
    const session = vi.spyOn(marketCalendar, 'sessionForDate').mockReturnValue({
      open: time(day + 'T14:30:00Z'), close: end, earlyClose: true,
    });
    try {
      const halfDayBars = bars.map((bar, i) => ({ ...bar, time: time((i ? day : '2026-11-25') + 'T14:30:00Z') }));
      const archive: BarResult = { bars: halfDayBars, archive: { lastDate: day, status: 'archive' },
        source: 'fixture', session: 'regular', delayed: true, adjusted: true };
      expect(indexCardPrice({ ...report, asOf: '2026-11-25' }, archive, undefined, received))
        .toMatchObject({ close: 110, day, observation: '收盤 11/27（來源：日 K 封存）' });
      const q = { symbol: report.symbol, asOf: end, price: 110, change: 10, changePercent: 10,
        regularSessionPrint: { price: 110, asOf: end } };
      const observed = { symbol: report.symbol, bars: halfDayBars, retrievedAt: received, quote: q };
      expect(indexCardPrice({ ...report, asOf: '2026-11-25' }, null, observed, received))
        .toMatchObject({ close: 110, day, observation: expect.stringMatching(/^收盤 11\/27/) });
      const early = { ...observed, quote: { ...q, asOf: end - 60, regularSessionPrint: { price: 110, asOf: end - 60 } } };
      expect(indexCardPrice({ ...report, asOf: '2026-11-25' }, null, early, received).observation).not.toMatch(/^收盤/);
    } finally { session.mockRestore(); }
  });
  it('never uses a different index, a future receipt or a later receipt date to advance the close', () => {
    for (const data of [{ ...packet, symbol: '^DJI' }, { ...packet, retrievedAt: now + 1 }])
      expect(indexCardPrice(report, null, data, now)).toMatchObject({ close: 100, day: '2026-12-18', changePct: -2 });
  });
  for (const symbol of ['^TWII', '^GSPC', '^N225', '^KS11', '^GDAXI']) {
    it(`${symbol}: a stale batch must not replace a newer local-date report`, () => {
      const asOf = time('2026-12-18T07:00:00Z');
      const stale = { symbol, bars: [], retrievedAt: now, quote: {
        symbol, price: 1, change: -10, changePercent: -90, asOf, indexObservation: { asOf },
      } };
      expect(indexCardPrice({ ...report, symbol, asOf: '2026-12-21' }, null, stale, now))
        .toMatchObject({ day: '2026-12-21', close: 100, changePct: -2 });
      const intraday = { ...stale, quote: { ...stale.quote, asOf: time('2026-12-21T06:00:00Z'), indexObservation: undefined } };
      expect(indexCardPrice({ ...report, symbol, asOf: '2026-12-21' }, null, intraday, now))
        .toMatchObject({ day: '2026-12-21', close: 100, changePct: -2 });
    });
  }
});

it('only promotes the completed official OTC quarter-end row, not a receipt from before close or another source', () => {
  const day = '2026-12-31', time = (stamp: string) => Date.parse(stamp) / 1000;
  const now = time('2026-12-31T17:30:00Z');
  const bars = [['2026-12-30', 299.96], [day, 302.22]].map(([date, close]) => ({
    time: time(date + 'T00:00:00Z'), open: Number(close), low: Number(close), high: Number(close), close: Number(close), volume: 0,
  }));
  const daily: BarResult = { source: 'test', session: 'regular', delayed: true, adjusted: false, bars,
    officialTpexCloseDay: day, asOf: time('2026-12-31T09:25:30Z') };
  const report = { symbol: '^TWOII', asOf: '2026-12-30', close: 299.96, changePct: -0.26 };
  expect(indexCardPrice(report, daily, undefined, now)).toMatchObject({ day, close: 302.22,
    changePct: (302.22 / 299.96 - 1) * 100, observation: '收盤 12/31（來源：櫃買中心官方日 K）' });
  for (const other of [{ ...daily, officialTpexCloseDay: undefined }, { ...daily, asOf: time('2026-12-31T04:00:00Z') },
    { ...daily, asOf: now + 60 }]) expect(indexCardPrice(report, other, undefined, now).day).toBe('2026-12-30');
  expect(indexCardPrice({ ...report, symbol: '^TWII' }, daily, undefined, now).close).toBe(299.96);
});
