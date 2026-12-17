import { expect, it, vi } from 'vitest';
import { mergeArchivedLive } from '../src/market-data/ArchiveFirstProvider';
import { KlineArchive, parseArchiveCsv } from '../src/market-data/KlineArchive';
import { usStockCandleGap } from '../src/market-data/indexCandleDay';
import { normalizeLive } from '../src/market-data/LiveQuotes';
import { usDailyClose } from '../src/market-data/stockClosingQuote';
import { MMS_ARCHIVE, MMS_ARCHIVE_PUBLISHED, MMS_CLOSE, MMS_NOW, mmsQuoteOnly } from './fixtures/mms-daily-gap';
import { archiveIndexFixture } from './fixtures/archive-index';

it('uses New York trade date for quotes but the trading-date key for daily candles', () => {
  const value = normalizeLive(mmsQuoteOnly(), 'MMS', MMS_NOW)!;
  const bar = value.bars.at(-1)!;
  const quote = value.quote!;
  expect(usStockCandleGap('MMS', '1D', bar.time, quote)).toEqual({ candleDay: '2026-12-14', quoteDay: '2026-12-15' });
  const lateUtc = { ...quote, asOf: Date.parse('2026-12-15T00:30:00Z') / 1000 };
  expect(usStockCandleGap('MMS', '1D', bar.time, lateUtc)).toBeNull();
  expect(usStockCandleGap('MMS', '5m', bar.time, quote)).toBeNull();
  expect(usStockCandleGap('MMS', '1D', bar.time, { ...quote, symbol: 'AAPL' })).toBeNull();
  expect(usStockCandleGap('MMS', '1D', bar.time, { ...quote, dataState: 'simulated' })).toBeNull();
});

it('keeps real MMS history with a quote-only tick and accepts a newer verified public archive without changing OHLCV', async () => {
  let now = MMS_NOW * 1000;
  let published = false;
  const fetcher = vi.fn(async (input: string | URL | Request) => {
    const url = new URL(String(input));
    const csv = published ? MMS_ARCHIVE_PUBLISHED : MMS_ARCHIVE;
    if (url.pathname.endsWith('/index/us/MMS.json')) return Response.json(archiveIndexFixture('MMS', { 2026: csv }));
    if (url.pathname.endsWith('/us/MMS/2026.csv')) return new Response(csv);
    return new Response(null, { status: 404 });
  });
  const archive = new KlineArchive({ baseUrl: 'https://archive.test/', cache: false, fetcher, now: () => now });
  const prior = (await archive.getDaily('MMS'))!;
  const value = normalizeLive(mmsQuoteOnly(), 'MMS', MMS_NOW)!;
  const waits = await mergeArchivedLive(prior, value, '1D', archive);
  expect(waits.quote?.price).toBe(62.34);
  expect(waits.bars).toEqual(prior.bars);
  expect(waits.source).toContain('尚未收到報價日的有效日 K');
  const rechecks = () => fetcher.mock.calls.filter(([url]) => String(url).includes('MMS.json?archive-reload=')).length;
  expect(rechecks()).toBe(1);
  published = true;
  expect((await mergeArchivedLive(waits, value, '1D', archive)).bars).toHaveLength(2);
  expect(rechecks()).toBe(1);
  now += 5 * 60_000;
  const arrived = await mergeArchivedLive(waits, value, '1D', archive);
  expect(rechecks()).toBe(2);
  expect(arrived.bars).toEqual(parseArchiveCsv(MMS_ARCHIVE_PUBLISHED, 'MMS', 2026).bars);
  expect(arrived.quote?.price).toBe(62.34);
  expect(usStockCandleGap('MMS', '1D', arrived.bars.at(-1)?.time, arrived.quote)).toBeNull();
});

it('retains a real newer US equity candle if the next payload only contains its quote', async () => {
  const value = normalizeLive(mmsQuoteOnly(), 'MMS', MMS_NOW)!;
  const history = { ...parseArchiveCsv(MMS_ARCHIVE, 'MMS', 2026), archive: { lastDate: '2026-12-14', status: 'archive' as const } };
  const archive = { getDaily: vi.fn(async () => history) } as unknown as KlineArchive;
  const bars = parseArchiveCsv(MMS_ARCHIVE_PUBLISHED, 'MMS', 2026).bars;
  const filled = await mergeArchivedLive(history, { ...value, bars }, '1D', archive);
  const next = await mergeArchivedLive(filled, value, '1D', archive);
  expect(next.bars).toEqual(bars);
  expect(next.source).toContain('日 K 沿用上次收到的同日資料');
});

it('locks the headline and change to the latest available candle without inventing a same-day post price', () => {
  const quote = { ...normalizeLive(mmsQuoteOnly(), 'MMS', MMS_NOW)!.quote!,
    extended: { post: { price: 62.34, asOf: MMS_CLOSE + 12600 } } };
  const prior = { ...parseArchiveCsv(MMS_ARCHIVE, 'MMS', 2026), archive: { lastDate: '2026-12-14', status: 'archive' as const } };
  const locked = usDailyClose('MMS', '1D', prior, quote, MMS_NOW)!;
  expect(locked.day).toBe('2026-12-14');
  expect(locked.headline.price).toBe(65.08);
  expect(locked.headline.change).toBeCloseTo(1.89);
  expect(locked.headline.extended?.post).toBeUndefined();
  expect(quote.price).toBe(62.34);
  expect(usDailyClose('MMS', '5m', prior, quote, MMS_NOW)).toBeNull();
  expect(usDailyClose('^GSPC', '1D', prior, { ...quote, symbol:'^GSPC' }, MMS_NOW)).toBeNull();
  expect(usDailyClose('2330.TW', '1D', prior, { ...quote, symbol:'2330.TW' }, MMS_NOW)).toBeNull();
});

it('ex-dividend $0.33: compare raw split-adjusted closes, never dividend-adjusted prices or the 19:30 print', () => {
  const packet = mmsQuoteOnly(), row = packet.chart.result[0]!;
  const post = MMS_CLOSE + 12600;
  const tape = row.indicators.quote[0]!;
  row.timestamp.push(MMS_CLOSE - 23400);
  tape.open.push(65.46); tape.high.push(65.46); tape.low.push(62.15); tape.close.push(62.34); tape.volume.push(730010);
  Object.assign(row, { events: { dividends: { ex: { date: row.timestamp[2], amount: 0.33 } } } });
  Object.assign(row.indicators, { adjclose: [{ adjclose: [62.86, 64.75, 62.34] }] });
  Object.assign(row.meta, { chartPreviousClose: 64.75, postMarketPrice: 61.01, postMarketTime: post });
  const value = normalizeLive(packet, 'MMS', MMS_NOW)!;
  const series = { ...parseArchiveCsv(MMS_ARCHIVE_PUBLISHED, 'MMS', 2026), bars: [...value.bars], source: 'Yahoo', asOf: MMS_NOW };
  const regular = usDailyClose('MMS', '1D', series, value.quote, MMS_NOW)!;
  expect(regular.headline.asOf).toBe(MMS_CLOSE);
  expect(regular.headline.price).toBe(value.bars.at(-1)!.close);
  expect(regular.headline.price).toBe(62.34);
  expect(regular.headline.change).toBeCloseTo(-2.74);
  expect(regular.headline.changePercent).toBeCloseTo(-4.21, 2);
  expect(regular.headline.extended?.post).toEqual({ price: 61.01, asOf: post });
  Object.assign(row.meta, { regularMarketPrice: 61.01, regularMarketTime: post });
  const conflict = normalizeLive(packet, 'MMS', MMS_NOW)!;
  expect(conflict.quote?.price).toBe(62.34);
  expect(conflict.quote?.regularSessionPrint).toBeUndefined();
  expect(conflict.quote?.extended?.post?.price).toBe(61.01);
  const stale = usDailyClose('MMS', '1D', series, { ...value.quote!, price: 65.08, asOf: MMS_CLOSE - 86400 }, MMS_NOW)!;
  expect(stale.headline.price).toBe(62.34);
  expect(stale.headline.asOf).toBe(MMS_CLOSE);
});
