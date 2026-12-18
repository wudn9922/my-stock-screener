import { describe, expect, it } from 'vitest';
import { parseTpexIndexDaily } from '../../supabase/functions/market-chart/tpex-index-daily';
import { normalizeLive, type LiveDaily } from '../src/market-data/LiveQuotes';
import { taiwanIndexObservation } from '../src/pages/taiwanIndexObservation';
import { latestConfirmedWorldIndexPrint, performanceRow, withWorldConfirmedClose, worldClosedIndexQuote } from '../src/pages/worldPerformance';

const time = (value: string) => Date.parse(value) / 1000;
const row = (stamp: string, close: number) => ({ time: time(stamp), open: close - 1, high: close + 3, low: close - 4, close, volume: 0 });
const previousDay = '2026-12-14';
const currentDay = '2026-12-15';
const dateTime = '2026-12-16T07:11:00Z';
const cashPayload = { aaData: [['115/12/15', '283.50', '284.50', '279.00', '280.77'], ['115/12/16', '279.00', '287.25', '278.50', '286.55']] };

describe('B18 R1 completed western venues', () => {
  it.each([
    ['^GSPC', '14:30'], ['^DJI', '14:30'], ['^IXIC', '14:30'], ['^SOX', '14:30'], ['^RUT', '14:30'],
    ['^FCHI', '08:00'], ['^GDAXI', '08:00'], ['^FTSE', '08:00'], ['^STOXX50E', '08:00'],
    ['^GSPTSE', '14:30'], ['^BVSP', '13:00'],
  ])('updates %s using its actual completed dated daily data even before a new Taiwan report', (symbol, open) => {
    const history = [row('2025-12-31T00:00:00Z', 80), row('2026-11-13T00:00:00Z', 85),
      row('2026-12-08T00:00:00Z', 95), row(previousDay + 'T00:00:00Z', 100)];
    const live = { symbol, bars: [row(`${previousDay}T${open}:00Z`, 100), row(`${currentDay}T${open}:00Z`, 110)], retrievedAt: time(dateTime) };
    const confirmed = worldClosedIndexQuote(symbol, previousDay, live, time(dateTime));
    expect(confirmed).toMatchObject({ day: currentDay, last: 110, sourceDayOnly: true });
    expect(confirmed?.r1d).toBeCloseTo(10);
    const calculated = performanceRow(withWorldConfirmedClose(symbol, history, confirmed));
    expect(calculated.r1d).toBeCloseTo(10);
    expect(calculated.r1w).toBeCloseTo(110 / 95 * 100 - 100);
    expect(calculated.r1m).toBeCloseTo(110 / 85 * 100 - 100);
    expect(calculated.ytd).toBeCloseTo(110 / 80 * 100 - 100);
    expect(worldClosedIndexQuote(symbol, '2026-12-16', live, time(dateTime))).toBeNull();
  });
  it('does not claim an unconfirmed same-day, full repeat, or metadata-repaired bar as a close', () => {
    const symbol = '^FCHI';
    const live: LiveDaily = { symbol, bars: [row('2026-12-14T08:00:00Z', 100), row('2026-12-15T08:00:00Z', 110)], retrievedAt: time('2026-12-15T14:00:00Z') };
    expect(worldClosedIndexQuote(symbol, previousDay, live, live.retrievedAt)).toBeNull();
    const complete = { ...live, retrievedAt: time(dateTime) };
    expect(worldClosedIndexQuote(symbol, previousDay, { ...complete, healedDailyCloseAt: live.bars[1]!.time }, complete.retrievedAt)).toBeNull();
    expect(worldClosedIndexQuote(symbol, previousDay, { ...complete, bars: [live.bars[0]!, { ...live.bars[0]!, time: live.bars[1]!.time }] }, complete.retrievedAt)).toBeNull();
    expect(latestConfirmedWorldIndexPrint(symbol, complete, live, time(dateTime))).toBe(complete);
  });
});

describe('B18 R2 official TPEx cash index', () => {
  it('accepts actual same-day OHLC and changes card, table, overlay together, without inventing a print time or volume', () => {
    const rows = parseTpexIndexDaily(cashPayload);
    expect(rows).toHaveLength(2);
    const t = time(dateTime);
    const live = normalizeLive({ atlasTpexIndexDaily: rows }, '^TWOII', t);
    expect(live?.bars[1]).toMatchObject({ low: 278.5, high: 287.25, close: 286.55, volumeUnknown: true });
    expect(live?.quote).not.toHaveProperty('regularSessionPrint');
    expect(taiwanIndexObservation('^TWOII', currentDay, live ?? undefined)).toBe('收盤 12/16（來源：櫃買中心官方日 K）');
    const final = worldClosedIndexQuote('^TWOII', currentDay, live ?? undefined, t);
    expect(final).toMatchObject({ day: '2026-12-16', last: 286.55, sourceDayOnly: true });
    expect(final?.r1d).toBeCloseTo((286.55 / 280.77 - 1) * 100);
    expect(withWorldConfirmedClose('^TWOII', [row('2026-12-15T00:00:00Z', 280.77)], final).at(-1)?.close).toBe(286.55);
    expect(normalizeLive({ atlasTpexIndexDaily: rows }, '^TWII', t)).toBeNull();
    expect(normalizeLive({ atlasTpexIndexDaily: rows }, '^TWOII', time('2026-12-16T05:28:00Z'))).toBeNull();
    expect(normalizeLive({ atlasTpexIndexDaily: rows }, '^TWOII', time('2026-12-17T07:28:00Z'))).toBeNull();
  });
  it('rejects duplicate rows, a total-return table and invalid OHLC; never substitutes a guess', () => {
    expect(parseTpexIndexDaily({ aaData: [cashPayload.aaData[0], cashPayload.aaData[0]] })).toEqual([]);
    expect(parseTpexIndexDaily({ aaData: [['115/12/15', '293.50', '284.50', '279.00', '280.77']] })).toEqual([]);
    expect(parseTpexIndexDaily({ tables: [{ title: '櫃買報酬指數', fields: ['日期', '開市', '最高', '最低', '收市'], data: cashPayload.aaData }] })).toEqual([]);
  });
});
