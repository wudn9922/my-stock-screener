import { describe, expect, it } from 'vitest';
import { normalizeLive } from '../src/market-data/LiveQuotes';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { indexStatus, indexUnit, indexZone, observeIndex } from '../src/market-data/foreignIndex';
import { asxQuoteFixture, asxSymbol } from './fixtures/asx-quote';
import { pendingIndexCandleDay } from '../src/market-data/indexCandleDay';
import { quoteStatus } from '../src/market-data/quoteStatus';

const epoch = (stamp: string) => Date.parse(stamp) / 1000;
const now = epoch('2026-12-07T09:00:27Z'); // Berlin 10:00, Taipei 17:00, New York before open.
const start = epoch('2026-12-07T08:00:00Z');
const end = epoch('2026-12-07T16:30:00Z');
const meta = { symbol: '^GDAXI', currency: 'EUR', exchangeTimezoneName: 'Europe/Berlin',
  regularMarketTime: epoch('2026-12-07T08:45:00Z'), regularMarketPrice: 100,
  currentTradingPeriod: { regular: { start, end } } };
const fixture = (overrides: Partial<typeof meta> = {}) => ({ chart: { result: [{
  meta: { ...meta, ...overrides }, timestamp: [start - 3 * 86400, start],
  indicators: { quote: [{ open: [98, 100], high: [99, 101], low: [97, 99], close: [98, 100], volume: [1, 2] }] },
}] } });

describe('foreign index chart provenance', () => {
  it('renders the source index unit and regular print, not US hours, USD or retrieval time', () => {
    const bars = normalizeYahooResponse(fixture(), now, '1D', '^GDAXI');
    expect(indexUnit('^GDAXI', bars.indexObservation)).toBe('指數點（EUR）');
    expect(quoteStatus('^GDAXI', bars.quote, now * 1000, now * 1000)).toBe('盤中（延遲） · 指數報價 12/07 16:45 台北');
    expect(normalizeLive(fixture(), '^GDAXI', now)?.quote?.indexObservation).toEqual(bars.indexObservation);
    expect(quoteStatus('^GDAXI', bars.quote, now * 1000, end * 1000)).toContain('已收盤');
    expect(quoteStatus('^GDAXI', bars.quote, now * 1000, (now + 86400) * 1000)).toContain('交易時段未確認');
  });
  it.each([
    { currentTradingPeriod: undefined },
    { currentTradingPeriod: { regular: { start: end, end: start } } },
    { currentTradingPeriod: { regular: { start: start - 86400, end: end - 86400 } } },
    { exchangeTimezoneName: 'America/New_York' },
  ])('never infers an exchange session from absent, stale or mismatched source metadata', patch => {
    const result = normalizeYahooResponse(fixture(patch), now, '1D', '^GDAXI');
    expect(quoteStatus('^GDAXI', result.quote, now * 1000, now * 1000)).toMatch(/^交易時段未確認/);
  });
  it('does not present a daily bar label as a print or infer a source currency in an older snapshot', () => {
    const result = normalizeYahooResponse(fixture({ regularMarketTime: undefined, currency: undefined }), now, '1D', '^GDAXI');
    expect(quoteStatus('^GDAXI', result.quote, now * 1000, now * 1000)).toContain('指數報價 —');
    expect(indexUnit('^GDAXI', result.indexObservation)).toBe('指數點');
    expect(quoteStatus('^GDAXI', { asOf: start }, now * 1000, now * 1000)).toBe('交易時段未確認 · 指數報價 —');
    expect(indexUnit('^GSPC')).toBeUndefined();
  });
});

it.each(['^TWII', '^TWOII'])('shows %s as points without altering session or feed metadata', symbol => {
  expect(indexUnit(symbol)).toBe('指數點');
  expect(indexUnit(symbol, { currency: 'TWD' })).toBe('指數點');
  expect(indexZone(symbol)).toBeUndefined();
  expect(indexStatus(symbol, { currency: 'TWD' }, now)).toBeUndefined();
});

it.each(['2330.TW', '6488.TWO'])('does not override the price currency of %s', symbol => {
  expect(indexUnit(symbol, { currency: 'TWD' })).toBeUndefined();
});

describe('source-verified foreign exchange zones', () => {
  it.each([
    ['^STOXX50E', 'Europe/Zurich'],
    ['^FTSE', 'Europe/London'],
    ['^N225', 'Asia/Tokyo'],
    ['^HSI', 'Asia/Hong_Kong'],
  ])('uses Yahoo’s exchangeTimezoneName for %s', (symbol, zone) => {
    expect(indexZone(symbol)).toBe(zone);
  });

  it('only accepts the published Zurich session for the EURO STOXX 50', () => {
    const regular = { start, end };
    const observed = observeIndex('^STOXX50E', {
      ...meta, exchangeTimezoneName: 'Europe/Zurich', currentTradingPeriod: { regular },
    }, now);
    expect(observed?.regular).toEqual(regular);
    expect(indexStatus('^STOXX50E', observed, now)).toMatch(/^盤中（延遲）/);
    const mismatched = observeIndex('^STOXX50E', { ...meta, exchangeTimezoneName: 'Europe/Berlin' }, now);
    expect(mismatched?.regular).toBeUndefined();
    expect(indexStatus('^STOXX50E', mismatched, now)).toMatch(/^交易時段未確認/);
  });

  it('does not treat a next-day Nikkei schedule as today’s after-close session', () => {
    const lastPrint = epoch('2026-12-07T06:45:03Z');
    const observed = observeIndex('^N225', {
      exchangeTimezoneName: 'Asia/Tokyo', currency: 'JPY', regularMarketTime: lastPrint,
      currentTradingPeriod: { regular: { start: epoch('2026-12-08T00:00:00Z'), end: epoch('2026-12-08T06:30:00Z') } },
    }, now);
    expect(observed?.asOf).toBe(lastPrint);
    expect(observed?.regular).toBeUndefined();
    expect(indexStatus('^N225', observed, now)).toMatch(/^交易時段未確認/);
  });
});

describe('Australian daily quote baseline', () => {
  const read = (raw: ReturnType<typeof asxQuoteFixture>) =>
    normalizeYahooResponse(raw, raw.chart.result[0]!.meta.regularMarketTime + 60, '1D', asxSymbol).quote;
  it('compares a Dec 4 print to the Dec 3 close, not to its own opening-timestamped daily candle', () => {
    const quote = read(asxQuoteFixture());
    expect(quote?.change).toBeCloseTo(40.30078125, 8);
    expect(quote?.changePercent).toBeCloseTo(0.44182, 4);
  });
  it('uses the latest row when the print belongs to a newer Sydney session', () => {
    const raw = asxQuoteFixture(epoch('2026-12-07T00:00:00Z'));
    raw.chart.result[0]!.meta.regularMarketPrice += 5;
    expect(read(raw)?.change).toBe(5);
  });
  it('never uses a second same-session observation as the comparison close', () => {
    const raw = asxQuoteFixture(), row = raw.chart.result[0]!;
    row.timestamp.push(row.meta.regularMarketTime);
    for (const column of Object.values(row.indicators.quote[0]!)) column.push(column[1]!);
    expect(read(raw)?.change).toBeCloseTo(40.30078125, 8);
  });
});

it('compares the venue print day and actual daily candle, not the fetch time or a manufactured close', () => {
  const print = epoch('2026-12-08T06:45:00Z');
  const bar = epoch('2026-12-07T00:00:00Z');
  const packet = fixture({ symbol: '^N225', currency: 'JPY', exchangeTimezoneName: 'Asia/Tokyo',
    regularMarketTime: print, regularMarketPrice: 60012.33 });
  const raw = packet.chart.result[0]!;
  raw.timestamp = [bar - 3 * 86400, bar];
  const bars = normalizeYahooResponse(packet, print + 60, '1D', '^N225');
  expect(bars.bars.at(-1)!.time).toBe(bar);
  expect(bars.quote?.price).toBe(60012.33);
  expect(pendingIndexCandleDay('^N225', '1D', bar, bars.quote)).toBe('2026-12-08');
  expect(pendingIndexCandleDay('^N225', '1W', bar, bars.quote)).toBeNull();
  expect(pendingIndexCandleDay('^N225', '1D', bar + 86400, bars.quote)).toBeNull();
  expect(pendingIndexCandleDay('^N225', '1D', bar, { ...bars.quote!, indexObservation: undefined })).toBeNull();
  // Toronto's UTC-midnight archive row is a date label, not an evening trade the previous day.
  expect(pendingIndexCandleDay('^GSPTSE', '1D', bar, { ...bars.quote!, symbol: '^GSPTSE',
    indexObservation: { asOf: epoch('2026-12-08T00:30:00Z') } })).toBeNull();
  // Native Sydney's session-open bar is Dec 8 locally despite its Dec 7 UTC stamp.
  expect(pendingIndexCandleDay('^AXJO', '1D', epoch('2026-12-07T23:00:00Z'), { ...bars.quote!, symbol: '^AXJO' })).toBeNull();
});
