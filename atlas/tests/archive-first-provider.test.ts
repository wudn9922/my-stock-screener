import { archiveIndexFixture } from './fixtures/archive-index';
import { describe, expect, it, vi } from 'vitest';
import { ArchiveFirstProvider, archiveQuote, mergeArchivedLive } from '../src/market-data/ArchiveFirstProvider';
import { KlineArchive, parseArchiveCsv } from '../src/market-data/KlineArchive';
import { EdgeYahooProvider } from '../src/market-data/EdgeYahooProvider';
import { aggregateBars } from '../src/market-data/StaticSeriesProvider';
import { getMarketProfile, type BarResult, type MarketDataProvider } from '../src/market-data/MarketDataProvider';
import { chartQuoteStatus } from '../src/market-data/quoteStatus';
import { MarketLoginRequiredError, marketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';

// These suites exercise a signed-in session; tests/market-proxy-access.test.ts covers the signed-out gate.
marketProxyAccess.useTokenSource(staticTokenSource('test-token'));

const body = 'Date,Open,High,Low,Close,Volume\n2026-01-02,100,102,99,101,1000\n2026-01-05,101,104,100,103,2000\n';
const make = () => {
  const calls: string[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input); calls.push(url);
    if(url.endsWith('/NEW.json'))return new Response('',{status:404});
    return new Response(url.endsWith('.json') ? JSON.stringify(archiveIndexFixture('AAPL',{2026:body})) : body);
  }) as typeof fetch;
  const archive = new KlineArchive({ fetcher, cache: false });
  const fallback = { id: 'test', supportedTimeframes: ['1D','1W','1M','5m'],
    getBars: vi.fn(async () => { throw new Error('Yahoo 502'); }),
    getQuote: vi.fn(async () => { throw new Error('Yahoo 502'); }),
  } satisfies MarketDataProvider;
  return { archive, fallback, calls };
};

describe('archive-first chart C2', () => {
  it('an intraday refresh is one fallback refresh, never a stale read first', async () => {
    const { archive, fallback } = make();
    const fresh = { bars: [], source: 'fresh', session: 'regular' as const, delayed: true, adjusted: true } as unknown as BarResult;
    const refreshing = { ...fallback, refreshBars: vi.fn(async () => fresh) };
    const provider = new ArchiveFirstProvider(refreshing, archive);
    await expect(provider.refreshBars('AAPL', '5m')).resolves.toBe(fresh);
    expect(refreshing.refreshBars).toHaveBeenCalledTimes(1);
    expect(fallback.getBars).not.toHaveBeenCalled();
  });
  it('BFCache restoration allows new requests without reviving an old pending fallback', async () => {
    const oldPage = new AbortController();
    let lifetime = oldPage.signal, finish!: (value: null) => void;
    const archive = {getDaily:vi.fn().mockReturnValueOnce(new Promise<null>(resolve=>{finish=resolve;})).mockResolvedValue(null)} as unknown as KlineArchive;
    const fallback = {id:'test',supportedTimeframes:['1D'] as const,
      getBars:vi.fn(async()=>({bars:[],source:'test',session:'regular' as const,delayed:true,adjusted:true})),
      getQuote:vi.fn(async()=>{throw new Error('unused');})};
    const provider=new ArchiveFirstProvider(fallback,archive,undefined,()=>lifetime);
    const pending=provider.getBars('AAPL','1D');
    oldPage.abort();lifetime=new AbortController().signal;finish(null);
    await expect(pending).rejects.toMatchObject({name:'AbortError'});
    expect(fallback.getBars).not.toHaveBeenCalled();
    await provider.getBars('AAPL','1D');
    expect(fallback.getBars).toHaveBeenCalledTimes(1);
  });
  it.each(['getBars','getQuote','getCorporateEvents'] as const)('does not start a late %s fallback after the owning document left', async method => {
    const page = new AbortController();
    let finish!: (value: null) => void;
    const archive = {getDaily:vi.fn(()=>new Promise<null>(resolve=>{finish=resolve;}))} as unknown as KlineArchive;
    const fallback = {id:'test',supportedTimeframes:['1D'] as const,
      getBars:vi.fn(async()=>{throw new Error('late fetch');}),getQuote:vi.fn(async()=>{throw new Error('late fetch');}),
      getCorporateEvents:vi.fn(async()=>{throw new Error('late fetch');})};
    const provider = new ArchiveFirstProvider(fallback,archive,undefined,()=>page.signal);
    const pending = method==='getBars' ? provider.getBars('AAPL','1D') : provider[method]('AAPL');
    page.abort();finish(null);
    await expect(pending).rejects.toMatchObject({name:'AbortError'});
    expect(fallback.getBars).not.toHaveBeenCalled();
    expect(fallback.getQuote).not.toHaveBeenCalled();
    expect(fallback.getCorporateEvents).not.toHaveBeenCalled();
  });
  it.each(['1D','1W','1M'] as const)('%s survives unavailable Yahoo without any five-year daily call', async timeframe => {
    const { archive, fallback } = make();
    const provider = new ArchiveFirstProvider(fallback, archive);
    const result = await provider.getBars('AAPL', timeframe);
    const daily = (await archive.getDaily('AAPL'))!;
    expect(result.bars).toEqual(timeframe === '1D' ? daily.bars : aggregateBars(daily.bars, timeframe, getMarketProfile('AAPL')));
    expect(result.archive).toMatchObject({ lastDate: '2026-01-05', status: 'archive' });
    expect(fallback.getBars).not.toHaveBeenCalled();
    expect((await provider.getQuote('AAPL')).price).toBe(103);
    expect(fallback.getQuote).not.toHaveBeenCalled();
  });
  it('falls back for absent symbols and preserves the intraday error', async () => {
    const { archive, fallback } = make();
    const provider = new ArchiveFirstProvider(fallback, archive);
    await expect(provider.getBars('NEW', '1D')).rejects.toThrow('Yahoo 502');
    await expect(provider.getBars('AAPL', '5m')).rejects.toThrow('Yahoo 502');
    expect(fallback.getBars).toHaveBeenCalledTimes(2);
  });
  it('older-period failure preserves the current archive bars and explains the limit', async () => {
    const { archive, fallback } = make();
    const yahoo = new EdgeYahooProvider('https://edge.test/market-chart', { fetcher: async () => new Response('', { status: 502 }) });
    const provider = new ArchiveFirstProvider(fallback, archive, yahoo);
    const current = await provider.getBars('AAPL', '1W');
    const extended = await provider.getOlderBars('AAPL', '1W', current);
    expect(extended.bars).toBe(current.bars);
    expect(extended.source).toContain('更早期間暫時無法取得');
    await expect(provider.getCorporateEvents('AAPL')).rejects.toThrow('502');
    expect((await provider.getBars('AAPL','1D')).bars).toHaveLength(2);
  });
  it('background events request monthly history with events and no 5-year daily request', async () => {
    const urls: string[] = [];
    const yahoo = new EdgeYahooProvider('/market-chart', { fetcher: async input => {
      urls.push(String(input));
      return new Response(JSON.stringify({ chart: { result: [{ meta: { symbol: 'AAPL' }, timestamp: [1767312000],
        indicators: { quote: [{ open:[100],high:[101],low:[99],close:[100],volume:[100] }] } }], error: null } }));
    } });
    await yahoo.getArchiveEvents('AAPL');
    expect(urls).toHaveLength(1);
    expect(urls[0]).toMatch(/^\/market-chart\?/);
    expect(new URL(urls[0]!, 'https://example.test').searchParams.get('interval')).toBe('1mo');
    expect(new URL(urls[0]!, 'https://example.test').searchParams.get('events')).toBe('1');
  });
  it.each(['1W', '1M'] as const)('%s ignores period outliers and requires consistent evidence or a matching historical join', async timeframe => {
    const { archive, fallback } = make();
    const yahoo = new EdgeYahooProvider('https://edge.test/market-chart');
    const provider = new ArchiveFirstProvider(fallback, archive, yahoo);
    const daily = (await archive.getDaily('AAPL'))!;
    const sample = daily.bars[0]!;
    const dates = Array.from({ length: 7 }, (_, i) => Date.UTC(2026, i, 7, 16) / 1000);
    const periods = aggregateBars(dates.map(time => ({ ...sample, time })), timeframe, getMarketProfile('AAPL'));
    const [earlier, ...overlap] = periods;
    const current = { ...daily, bars: overlap };
    const half = (bar: typeof sample) => ({ ...bar, open: bar.open / 2, high: bar.high / 2, low: bar.low / 2, close: bar.close / 2 });
    const native = vi.spyOn(yahoo, 'getArchiveHistory');
    const full = vi.spyOn(yahoo, 'getBars').mockResolvedValue({ ...daily, bars: daily.bars.map(half) });
    native.mockResolvedValue({ ...current, bars: periods.map((bar, i) => i === 3 || i === periods.length - 1 ? half(bar) : bar) });
    expect((await provider.getOlderBars('AAPL', timeframe, current)).bars).toEqual(periods);
    expect(full).not.toHaveBeenCalled();
    native.mockResolvedValue({ ...current, bars: [half(earlier!), half(overlap[0]!), ...overlap.slice(1)] });
    const held = await provider.getOlderBars('AAPL', timeframe, current);
    expect(held.bars).toEqual(overlap);
    expect(held.source).toContain('價格基準待確認');
    expect(full).not.toHaveBeenCalled();
    native.mockResolvedValue({ ...current, bars: periods.map(half) });
    const result = await provider.getOlderBars('AAPL', timeframe, current);
    expect(result.archive?.status).toBe('split');
    expect(result.bars.every(bar => bar.close < 60)).toBe(true);
    expect(full).toHaveBeenCalledTimes(1);
    full.mockRejectedValueOnce(new Error('Yahoo unavailable'));
    const unavailable = await provider.getOlderBars('AAPL', timeframe, current);
    expect(unavailable.archive?.status).toBe('archive');
    expect(unavailable.bars).toBe(current.bars);
  });
  it('merges missing dates, retains same-date archive values, and replaces a split price basis as a whole', async () => {
    const { archive, fallback } = make();
    const current = await new ArchiveFirstProvider(fallback, archive).getBars('AAPL', '1D');
    const last = current.bars.at(-1)!;
    const next = { ...last, time: last.time + 86400, close: 104 };
    const value = { symbol: 'AAPL', bars: [last, next], retrievedAt: 1800000000 };
    expect((await mergeArchivedLive(current, value, '1D', archive)).bars).toHaveLength(3);
    const extended = parseArchiveCsv(body + '2026-01-06,103,105,102,104,1000\n2026-01-07,104,106,103,105,1000\n2026-01-08,105,107,104,106,1000\n', 'AAPL', 2026).bars;
    const extendedCurrent = { ...current, bars: extended, archive: { ...current.archive!, lastDate: '2026-01-08' } };
    vi.spyOn(archive, 'getDaily').mockResolvedValue(extendedCurrent);
    const fullBars = extended.map(bar => ({ ...bar, open: bar.open / 2, high: bar.high / 2, low: bar.low / 2, close: bar.close / 2 }));
    const split = fullBars.at(-1)!;
    const result = await mergeArchivedLive(extendedCurrent, { ...value, bars: fullBars }, '1D', archive);
    expect(result.bars).toEqual(fullBars);
    expect(result.archive?.status).toBe('split'); expect(result.source).toContain('一致倍率差異');
    const yahoo = new EdgeYahooProvider('https://edge.test/market-chart');
    const fetchFull = vi.spyOn(yahoo, 'getBars').mockResolvedValue({ ...current, bars: fullBars });
    const full = await new ArchiveFirstProvider(fallback, archive, yahoo).getOlderBars('AAPL', '1D', result);
    expect(full.bars).toEqual(fullBars);
    expect(fetchFull).toHaveBeenCalledExactlyOnceWith('AAPL','1D',undefined,undefined);
    const updated = await mergeArchivedLive(full, { ...value, bars: [split] }, '1D', archive);
    expect(updated.bars).toEqual(fullBars); // later live ticks must not discard restored Yahoo history
  });
  it('preserves the partial archive status and source when live data arrives', async () => {
    const { archive, fallback } = make();
    const current = await new ArchiveFirstProvider(fallback, archive).getBars('AAPL', '1D');
    vi.spyOn(archive, 'getDaily').mockResolvedValue({ ...current, archive: { ...current.archive!, incomplete: true } });
    const last = current.bars.at(-1)!;
    const newer = { ...last, time: last.time + 86400 };
    const result = await mergeArchivedLive(current, { symbol: 'AAPL', bars: [newer], retrievedAt: 1800000000 }, '1D', archive);
    expect(result.bars).toHaveLength(3);
    expect(result.archive).toMatchObject({ status: 'live', incomplete: true });
    expect(result.source).toContain('部分年度暫時無法讀取');
  });
  it('archive quotes report the actual TW/US close (including daylight saving) rather than midnight', () => {
    const sample = (iso: string): BarResult => ({ bars: [{ time: Date.parse(iso)/1000, open:100,high:101,low:99,close:100,volume:1 }], source:'archive',session:'regular',delayed:true,adjusted:true });
    expect(new Date(archiveQuote('AAPL',sample('2026-01-05')).asOf*1000).toISOString()).toBe('2026-01-05T21:00:00.000Z');
    expect(new Date(archiveQuote('AAPL',sample('2026-07-06')).asOf*1000).toISOString()).toBe('2026-07-06T20:00:00.000Z');
    expect(new Date(archiveQuote('2330.TW',sample('2026-07-06')).asOf*1000).toISOString()).toBe('2026-07-06T05:30:00.000Z');
  });
});

describe('Taiwan daily row published after the index was read', () => {
  const head = 'Date,Open,High,Low,Close,Volume\n2026-12-29,30.6,31,30.4,30.8,90000\n2026-12-30,30.5,31.1,30.5,30.95,134134\n';
  const full = head + '2026-12-31,30.75,32.8,30.75,32.15,382856\n';
  const close = Date.parse('2026-12-31T13:30:00+08:00') / 1000;
  const setup = () => {
    let published = false; const paths: string[] = [];
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input); paths.push(url);
      if (!url.includes('/tw/1618.TW')) return new Response('', { status: 404 });
      const rows = published ? full : head;
      return new Response(url.includes('.json') ? JSON.stringify(archiveIndexFixture('1618.TW', { 2026: rows })) : rows);
    }) as typeof fetch;
    let now = close * 1000;
    const archive = new KlineArchive({ fetcher, cache: false, now: () => now });
    const live = (at: number) => { now = at * 1000; return { symbol: '1618.TW', retrievedAt: at, bars: [{ time: Date.parse('2026-12-31T09:00:00+08:00') / 1000,
      open: 30.75, high: 32.8, low: 30.75, close: 32.15, volume: 382000 }],
      quote: { symbol: '1618.TW', price: 32.15, change: 1.2, changePercent: 3.88, asOf: close + 12 } }; };
    return { archive, live, paths, publish: () => { published = true; } };
  };
  const reloads = (paths: string[]) => paths.filter(path => path.includes('archive-reload') && path.includes('.json')).length;

  it('rereads the index in the evening and replaces the provisional candle', async () => {
    const { archive, live, paths, publish } = setup();
    const current = (await archive.getDaily('1618.TW'))!;
    const afternoon = await mergeArchivedLive(current, live(close + 1800), '1D', archive);
    expect(afternoon.archive?.lastDate).toBe('2026-12-30'); expect(afternoon.bars).toHaveLength(3);
    expect(reloads(paths)).toBe(0); // nothing is published yet: no request
    publish();
    const evening = await mergeArchivedLive(afternoon, live(close + 6 * 3600), '1D', archive);
    expect(evening.archive?.lastDate).toBe('2026-12-31');
    expect(evening.bars).toHaveLength(3); expect(evening.bars.at(-1)).toMatchObject({ close: 32.15, volume: 382856 });
    await mergeArchivedLive(evening, live(close + 6 * 3600 + 60), '1D', archive);
    expect(reloads(paths)).toBe(1);
  });
  it('keeps the live candle and asks at most once in five minutes while the row is late', async () => {
    const { archive, live, paths } = setup();
    const current = (await archive.getDaily('1618.TW'))!;
    for (const later of [0, 60, 120]) {
      const merged = await mergeArchivedLive(current, live(close + 5 * 3600 + later), '1D', archive);
      expect(merged.bars.at(-1)?.close).toBe(32.15); expect(merged.archive?.lastDate).toBe('2026-12-30');
    }
    expect(reloads(paths)).toBe(1);
  });
});

describe('overseas index for a visitor without market access', () => {
  // 11/26 is a New York holiday, not a Tokyo one.
  const rows = 'Date,Open,High,Low,Close,Volume\n2026-11-25,100,102,99,101,\n2026-11-26,101,104,100,103,\n2026-11-27,103,106,102,105,\n';
  const setup = (refusal: Error, status = 200) => {
    const paths: string[] = [];
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input); paths.push(url);
      if (status !== 200) return new Response('', { status });
      return new Response(url.endsWith('.json') ? JSON.stringify(archiveIndexFixture('^N225', { 2026: rows }, 'global')) : rows);
    }) as typeof fetch;
    const refuse = async () => { throw refusal; };
    const live = { id: 'test', supportedTimeframes: ['1D', '1W', '1M', '5m'], getBars: vi.fn(refuse), getQuote: vi.fn(refuse) } satisfies MarketDataProvider;
    return { provider: new ArchiveFirstProvider(live, new KlineArchive({ fetcher, cache: false })), live, paths };
  };
  it('reads the public world archive for daily, weekly bars and the quote, on Tokyo dates', async () => {
    const { provider } = setup(new MarketLoginRequiredError());
    const daily = await provider.getBars('^N225', '1D');
    expect(daily.bars.map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10))).toEqual(['2026-11-25', '2026-11-26', '2026-11-27']);
    expect(daily.archive).toMatchObject({ status: 'archive', lastDate: '2026-11-27' });
    expect((await provider.getBars('^N225', '1W')).bars).toMatchObject([{ open: 100, high: 106, low: 99, close: 105 }]);
    const quote = await provider.getQuote('^N225');
    expect(quote).toMatchObject({ price: 105, change: 2 });
    expect(chartQuoteStatus('^N225', quote)).toBe('封存收盤 2026/11/27');
  });
  it('leaves signed-in results, other failures and intraday intervals to the live provider', async () => {
    const down = setup(new Error('Yahoo 502'));
    await expect(down.provider.getBars('^N225', '1D')).rejects.toThrow('Yahoo 502');
    const signedIn = setup(new Error('unused'));
    const native = { bars: [], source: 'Yahoo', session: 'regular', delayed: true, adjusted: true } as unknown as BarResult;
    signedIn.live.getBars.mockResolvedValue(native as never);
    await expect(signedIn.provider.getBars('^N225', '1D')).resolves.toBe(native);
    const intraday = setup(new MarketLoginRequiredError());
    await expect(intraday.provider.getBars('^N225', '5m')).rejects.toBeInstanceOf(MarketLoginRequiredError);
    expect([...down.paths, ...signedIn.paths, ...intraday.paths]).toEqual([]);
  });
  it.each([404, 500])('still asks for a login when the archive answers %s', async status => {
    const { provider } = setup(new MarketLoginRequiredError(), status);
    await expect(provider.getBars('^N225', '1D')).rejects.toBeInstanceOf(MarketLoginRequiredError);
    await expect(provider.getQuote('^N225')).rejects.toBeInstanceOf(MarketLoginRequiredError);
  });
});
