import 'fake-indexeddb/auto';
import { afterEach, expect, it, vi } from 'vitest';
import type { BarResult, MarketDataProvider } from '../src/market-data/MarketDataProvider';

// Synthetic bars have no quarantined sessions; cache behavior must not depend on the live correction ledger.
vi.mock('../.inputs/compiled-kline-quarantine.json', () => ({ quarantined: [] }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.doUnmock('../src/market-data/createScreenerMarketProvider');
  vi.doUnmock('../src/market-data/KlineArchive');
  vi.resetModules();
});

const daily = (date: string, close: number): BarResult => {
  const time = Date.parse(`${date}T14:30:00Z`) / 1000;
  return {
    bars: [{ time, open: close, high: close + 1, low: close - 1, close, volume: 1000 }],
    source: 'Fixture daily history', session: 'regular', delayed: true, adjusted: false, asOf: time + 23_400,
  };
};

it('shares pending overview requests and preserves both source metadata and the world archive preference', async () => {
  const data = { ...daily('2026-12-03', 105), cacheStatus: 'stale' as const };
  let finish!: (value: BarResult) => void;
  const pending = new Promise<BarResult>(resolve => { finish = resolve; });
  const getBars = vi.fn(() => pending);
  const getGlobalIndexDaily = vi.fn().mockResolvedValue(null);
  vi.doMock('../src/market-data/KlineArchive', () => ({
    isGlobalArchivedIndex: (symbol: string) => symbol === '^GSPC',
    klineArchive: () => ({ getGlobalIndexDaily }),
  }));
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => ({ getBars }) }));
  const { getDailyBars, getDailyBarResult, getWorldIndexHistory } = await import('../src/app/dataSources');

  const volume = getDailyBarResult('^GSPC');
  const benchmark = getDailyBarResult('^GSPC');
  const chart = getDailyBars('^GSPC');
  const world = getWorldIndexHistory('^GSPC');
  await Promise.resolve(); // Allow the archive miss to take the normal provider path.
  expect(getBars).toHaveBeenCalledExactlyOnceWith('^GSPC', '1D');
  expect(volume).toBe(benchmark);
  finish(data);
  expect(await volume).toBe(data);
  expect(await chart).toBe(data.bars);
  expect(await world).toEqual({ bars: data.bars });

  const archive = { ...daily('2026-12-04', 108), archive: { lastDate: '2026-12-04', status: 'archive' } };
  getGlobalIndexDaily.mockResolvedValueOnce(archive);
  expect(await getWorldIndexHistory('^GSPC')).toEqual({ bars: archive.bars, archiveDate: '2026-12-04' });
  expect(getBars).toHaveBeenCalledTimes(1);
});

it('only uses unique, unrepaired native Sydney daily history when the permanent archive is unavailable', async () => {
  const { marketCalendar } = await import('../src/market-data/MarketCalendar');
  const { normalizeYahooResponse } = await import('../src/market-data/YahooNormalizer');
  vi.spyOn(marketCalendar, 'ensure').mockResolvedValue(undefined);
  vi.spyOn(marketCalendar, 'sessionForDate').mockImplementation((market, date) => market === 'AU' && date === '2026-12-12' ? null : undefined);
  const sec = (iso: string) => Date.parse(iso) / 1000;
  const dated = (iso: string, high = 105) => ({ time: sec(iso), open: 103, high, low: 102, close: 104, volume: 8 });
  const prior = dated('2026-12-15T23:00:00Z'), next = dated('2026-12-16T23:00:00Z'), current = dated('2026-12-17T23:00:00Z');
  const weekend = dated('2026-12-11T23:00:00Z');
  const received = sec('2026-12-17T05:16:00Z'), now = sec('2026-12-18T00:30:00Z');
  const rawResult = (rows: ReturnType<typeof dated>[], metadata: object = {}, seen = received) => ({
    ...normalizeYahooResponse({ chart: { result: [{ meta: {
      symbol: '^AXJO', instrumentType: 'INDEX', currency: 'AUD', exchangeTimezoneName: 'Australia/Sydney', dataGranularity: '1d',
      regularMarketTime: sec('2026-12-17T05:11:00Z'), regularMarketPrice: 104, ...metadata,
    }, timestamp: rows.map(row => row.time), indicators: { quote: [Object.fromEntries((['open', 'high', 'low', 'close', 'volume'] as const)
      .map(key => [key, rows.map(row => row[key])]))] } }] } }, seen, '1D', '^AXJO'),
    // Controlled fresh transport for each case; the raw body and candle proof remain from `seen`.
    asOf: now,
  });
  const archive = { bars: [prior, next], archive: { lastDate: '2026-12-17', status: 'archive' } };
  const getBars = vi.fn()
    .mockResolvedValueOnce(rawResult([prior, next], { currency: 'USD' }))
    .mockResolvedValueOnce(rawResult([prior, next], { dataGranularity: '5m' }))
    .mockResolvedValueOnce(rawResult([prior, next], { dataGranularity: undefined }))
    .mockResolvedValueOnce(rawResult([prior, next, { ...next, time: next.time + 300 }]))
    .mockResolvedValueOnce(rawResult([prior, { ...next, high: 103.7 }]))
    .mockResolvedValueOnce(rawResult([prior, next], { atlasIntradayFill: ['2026-12-17'] }))
    .mockResolvedValue(rawResult([weekend, prior, next, current], {}, now));
  const getGlobalIndexDaily = vi.fn().mockResolvedValue(null);
  vi.doMock('../src/market-data/KlineArchive', () => ({
    isGlobalArchivedIndex: (symbol: string) => symbol === '^AXJO', klineArchive: () => ({ getGlobalIndexDaily }),
  }));
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => ({ getBars, refreshBars: getBars }) }));
  vi.spyOn(Date, 'now').mockReturnValue(now * 1000);
  const { getWorldIndexHistory, marketProvider } = await import('../src/app/dataSources');
  expect(await getWorldIndexHistory('^AXJO')).toEqual({ bars: [] });
  for (const expected of [[], [], [prior], [prior], [prior], [prior, next]]) {
    await marketProvider().refreshBars!('^AXJO', '1D');
    expect(await getWorldIndexHistory('^AXJO')).toEqual({ bars: expected });
  }
  getGlobalIndexDaily.mockResolvedValueOnce(archive);
  expect(await getWorldIndexHistory('^AXJO')).toEqual({ bars: archive.bars, archiveDate: '2026-12-17' });
});

it('evicts a failed overview request so a retry can recover', async () => {
  const data = daily('2026-12-04', 108);
  const getBars = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(data);
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => ({ getBars }) }));
  const { getDailyBarResult } = await import('../src/app/dataSources');
  await expect(getDailyBarResult('^GSPC')).rejects.toThrow('offline');
  expect(await getDailyBarResult('^GSPC')).toBe(data);
  expect(getBars).toHaveBeenCalledTimes(2);
});

it('lets the actual provider share its normal TTL, re-read after a new session and expose a later explicit refresh', async () => {
  const { CachedMarketDataProvider } = await import('../src/market-data/CachedMarketDataProvider');
  const dayOne = daily('2026-12-03', 105);
  dayOne.asOf = Date.parse('2026-12-03T21:10:00Z') / 1000;
  const dayTwo = daily('2026-12-04', 108);
  const correctedClose = daily('2026-12-04', 109);
  const getBars = vi.fn().mockResolvedValueOnce(dayOne).mockResolvedValueOnce(dayTwo);
  const refreshBars = vi.fn().mockResolvedValue(correctedClose);
  const upstream: MarketDataProvider = { id: 'fixture-overview', supportedTimeframes: ['1D'], getBars, getQuote: vi.fn(), refreshBars };
  let now = Date.parse('2026-12-03T21:10:00Z');
  vi.spyOn(Date, 'now').mockImplementation(() => now);
  const cached = new CachedMarketDataProvider(upstream, { dbName: `overview-${crypto.randomUUID()}`, now: () => now });
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => cached }));
  const { getDailyBars, getDailyBarResult, marketProvider } = await import('../src/app/dataSources');

  try {
    const first = await getDailyBarResult('AAPL');
    expect(first).toMatchObject({ bars: dayOne.bars, cacheStatus: 'fresh', source: dayOne.source });
    now += 10_000;
    expect(await getDailyBarResult('AAPL')).toBe(first); // No additional “· cached” label.
    expect(await getDailyBars('AAPL')).toEqual(dayOne.bars);
    expect(getBars).toHaveBeenCalledTimes(1);

    now = Date.parse('2026-12-04T21:10:00Z');
    const [volume, benchmarkBars] = await Promise.all([getDailyBarResult('AAPL'), getDailyBars('AAPL')]);
    expect(volume).toMatchObject({ bars: dayTwo.bars, cacheStatus: 'fresh' });
    expect(benchmarkBars).toEqual(dayTwo.bars);
    expect(getBars).toHaveBeenCalledTimes(2);

    now += 500;
    await marketProvider().refreshBars!('AAPL', '1D');
    expect(await getDailyBars('AAPL')).toEqual(correctedClose.bars);
    expect(refreshBars).toHaveBeenCalledTimes(1);
    expect(getBars).toHaveBeenCalledTimes(2);
  } finally {
    await cached.close();
  }
});

it('does not freeze a valid stale-offline fallback after the provider becomes reachable again', async () => {
  const { CachedMarketDataProvider } = await import('../src/market-data/CachedMarketDataProvider');
  const { MarketDataUnavailableError } = await import('../src/market-data/ProviderErrors');
  const previous = daily('2026-12-03', 105);
  const available = daily('2026-12-04', 108);
  const getBars = vi.fn()
    .mockResolvedValueOnce(previous)
    .mockRejectedValueOnce(new MarketDataUnavailableError('Fixture offline'))
    .mockResolvedValueOnce(available);
  const upstream: MarketDataProvider = { id: 'fixture-overview', supportedTimeframes: ['1D'], getBars, getQuote: vi.fn() };
  let now = Date.parse('2026-12-03T21:10:00Z');
  vi.spyOn(Date, 'now').mockImplementation(() => now);
  const cached = new CachedMarketDataProvider(upstream, { dbName: `offline-overview-${crypto.randomUUID()}`, now: () => now });
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => cached }));
  const { getDailyBarResult } = await import('../src/app/dataSources');

  try {
    expect(await getDailyBarResult('SPY')).toMatchObject({ bars: previous.bars, cacheStatus: 'fresh' });
    now = Date.parse('2026-12-04T21:10:00Z');
    const offline = await getDailyBarResult('SPY');
    expect(await getDailyBarResult('SPY')).toMatchObject({ bars: available.bars, cacheStatus: 'fresh' });
    expect(offline).toMatchObject({ bars: previous.bars, cacheStatus: 'stale' });
    expect(getBars).toHaveBeenCalledTimes(3);
  } finally {
    await cached.close();
  }
});

it('retains fresh incomplete archives across 150 other tickers only until the original observation expires', async () => {
  const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-12-03T21:00:40Z'));
  const result = { ...daily('2026-12-03', 105), archive: { lastDate: '2026-12-03', status: 'archive', incomplete: true } };
  const getBars = vi.fn().mockResolvedValue(result);
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => ({ getBars }) }));
  const { getDailyBarResult } = await import('../src/app/dataSources');
  const original = await getDailyBarResult('AAPL');
  await Promise.all(Array.from({ length: 151 }, (_, i) => getDailyBarResult('ABC' + i)));
  expect(await getDailyBarResult('aapl')).toBe(original);
  expect(getBars).toHaveBeenCalledTimes(152);
  clock.mockReturnValue(Date.parse('2026-12-03T21:01:00Z'));
  await getDailyBarResult('AAPL');
  expect(getBars).toHaveBeenCalledTimes(153);
});

it('manual refresh supersedes a pending read without evicting another exchange or letting an old result replace it', async () => {
  vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-12-03T21:00:00Z'));
  let finish!: (value: BarResult) => void, finishRefresh!: (value: BarResult) => void;
  const old = new Promise<BarResult>(resolve => { finish = resolve; });
  const refreshing = new Promise<BarResult>(resolve => { finishRefresh = resolve; });
  const latest = daily('2026-12-03', 111), other = daily('2026-12-03', 44);
  const getBars = vi.fn().mockReturnValueOnce(old).mockResolvedValue(other);
  const refreshBars = vi.fn().mockReturnValue(refreshing);
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider: () => ({ getBars, refreshBars }) }));
  const { getDailyBarResult, marketProvider } = await import('../src/app/dataSources');
  const inFlight = getDailyBarResult('2330.TW');
  await getDailyBarResult('2330.TWO');
  const refreshed = marketProvider().refreshBars!('2330.tw', '1D');
  expect(getDailyBarResult('2330.TW')).toBe(refreshed);
  finish(daily('2026-12-03', 10));
  await inFlight;
  finishRefresh(latest);
  expect(await refreshed).toBe(latest);
  expect(await getDailyBarResult('2330.TW')).toBe(latest);
  expect(await getDailyBarResult('2330.TWO')).toBe(other);
  expect(getBars).toHaveBeenCalledTimes(2);
});

it('reads the last traded archived close for a header without a live quote, never a private provider', async () => {
  const bar = (date: string, close: number, noTrade?: true) => ({ time: Date.parse(`${date}T01:00:00Z`) / 1000, open: close, high: close, low: close, close, volume: noTrade ? 0 : 9, ...(noTrade ? { noTrade } : {}) });
  const getDaily = vi.fn().mockResolvedValueOnce({ bars: [bar('2026-12-18', 100), bar('2026-12-21', 110), bar('2026-12-22', 110, true)] }).mockResolvedValueOnce(null);
  const createScreenerMarketProvider = vi.fn();
  vi.doMock('../src/market-data/KlineArchive', () => ({ isGlobalArchivedIndex: () => false, klineArchive: () => ({ getDaily }) }));
  vi.doMock('../src/market-data/createScreenerMarketProvider', () => ({ createScreenerMarketProvider }));
  const { getArchivedClose } = await import('../src/app/dataSources');
  const close = await getArchivedClose('2330.TW');
  expect(close).toMatchObject({ day: '2026-12-21', close: 110 });
  expect(close!.changePercent).toBeCloseTo(10);
  expect(getDaily.mock.calls[0]![1].from).toBeGreaterThan(0); // bounded: not the full history
  expect(await getArchivedClose('9999.TW')).toBeNull();
  expect(createScreenerMarketProvider).not.toHaveBeenCalled();
});
