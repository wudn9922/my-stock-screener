import { expect, it } from 'vitest';
import { mergeArchiveDaily, parseArchiveCsv } from '../src/market-data/KlineArchive';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { calendarDate, getMarketProfile } from '../src/market-data/MarketProfile';

// PR #224 real response shape: ^TWII 11/04 and 11/05 originally all-null;
// the Edge response rebuilds them from 5m and annotates the dates in meta.
import { D5, intradayFilledPayload as payload } from './fixtures/intraday-fill';
it.each(['2026-11-03','2026-11-04'])('merges #224 filled sessions by exchange date with archive through %s', cutoff => {
  const now = D5+3600, market=getMarketProfile('^TWII');
  expect(normalizeYahooResponse(payload(false),now,'1D','^TWII').bars.map(b=>calendarDate(b.time,market))).toEqual(['2026-11-03']);
  const rows='2026-11-03,44481.59,44614.64,43191.58,43307.54,4346200\n'
    +(cutoff.endsWith('04')?'2026-11-04,43000,43102,42898,42948.91,200\n':'');
  const archived=parseArchiveCsv('Date,Open,High,Low,Close,Volume\n'+rows,'^TWII',2026).bars;
  const recent=normalizeYahooResponse(payload(true),now,'1D','^TWII').bars;
  const first=mergeArchiveDaily(archived,recent,'^TWII',cutoff);
  expect(first.splitMismatch).toBe(false);
  expect(first.bars.map(b=>calendarDate(b.time,market))).toEqual(['2026-11-03','2026-11-04','2026-11-05']);
  const tick={...recent.at(-1)!,time:D5+300,close:43260,high:43300};
  const next=mergeArchiveDaily(first.bars,[...recent,tick],'^TWII',cutoff);
  expect(next.bars).toHaveLength(3);
  expect(next.bars.map(b=>calendarDate(b.time,market))).toEqual(['2026-11-03','2026-11-04','2026-11-05']);
  expect(next.bars.at(-1)?.close).toBe(43260);
  for(const bar of archived) expect(next.bars.find(b=>calendarDate(b.time,market)===calendarDate(bar.time,market))).toEqual(bar);
});

it('keeps the dated archive on a quote-only tick, then accepts actual session OHLC and never rolls it back to yesterday on the next quote-only tick', async () => {
  const { mergeArchivedLive } = await import('../src/market-data/ArchiveFirstProvider');
  const { normalizeLive } = await import('../src/market-data/LiveQuotes');
  const { pendingIndexCandleDay } = await import('../src/market-data/indexCandleDay');
  const now = D5 + 3600, symbol = '^TWII';
  const full = normalizeLive(payload(true), symbol, now)!;
  const partial = normalizeLive(payload(false), symbol, now)!;
  const history = { ...normalizeYahooResponse(payload(true), now, '1D', symbol),
    bars: full.bars.slice(0, 2), archive: { status: 'archive' as const, lastDate: '2026-11-04' } };
  const archive = { getDaily: async () => history } as unknown as import('../src/market-data/KlineArchive').KlineArchive;
  const last = history.bars.at(-1)!.time;
  expect(pendingIndexCandleDay(symbol, '1D', last, undefined)).toBeNull();
  expect(pendingIndexCandleDay(symbol, '1D', last, { ...partial.quote!, symbol: '^TWOII' })).toBeNull();
  const waiting = await mergeArchivedLive(history, partial, '1D', archive);
  expect(waiting.bars).toEqual(history.bars);
  expect(waiting.quote?.price).toBe(43250);
  expect(pendingIndexCandleDay(symbol, '1D', last, waiting.quote)).toBe('2026-11-05');
  const arrived = await mergeArchivedLive(waiting, full, '1D', archive);
  expect(arrived.bars.at(-1)).toEqual(full.bars.at(-1));
  expect(pendingIndexCandleDay(symbol, '1D', arrived.bars.at(-1)!.time, arrived.quote)).toBeNull();
  const newerQuote = { ...partial, quote: { ...partial.quote!, asOf: partial.quote!.asOf + 60, price: 43190 } };
  const kept = await mergeArchivedLive(arrived, newerQuote, '1D', archive);
  expect(kept.quote?.price).toBe(43190);
  expect(kept.bars).toEqual(arrived.bars);
  expect(history.bars).toHaveLength(2);
  expect(kept.source).toContain('日 K 沿用上次收到的同日資料');
  // A newly discovered incompatible overlapping price basis still withholds the session.
  const incompatiblePartial = { ...partial, bars: partial.bars.map(bar => ({ ...bar, close: bar.close / 3 })) };
  expect((await mergeArchivedLive(arrived, incompatiblePartial, '1D', archive)).bars).toEqual(history.bars);
  const unsafe = { ...full, bars: full.bars.map((bar, i) => i === 1 ? { ...bar, close: bar.close * 2 } : bar) };
  expect((await mergeArchivedLive(arrived, unsafe, '1D', archive)).bars).toEqual(history.bars);
});
