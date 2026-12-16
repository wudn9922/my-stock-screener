import { expect, it, vi } from 'vitest';
import { mergeArchivedLive } from '../src/market-data/ArchiveFirstProvider';
import { KlineArchive, parseArchiveCsv } from '../src/market-data/KlineArchive';
import { usStockCandleGap } from '../src/market-data/indexCandleDay';
import { normalizeLive } from '../src/market-data/LiveQuotes';
import { MMS_ARCHIVE, MMS_ARCHIVE_PUBLISHED, MMS_NOW, mmsQuoteOnly } from './fixtures/mms-daily-gap';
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
