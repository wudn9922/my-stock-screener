import 'fake-indexeddb/auto';
import splitSnapshots from './fixtures/market/split-misdetection-snapshots.json';
import { archiveIndexFixture } from './fixtures/archive-index';
import { describe, expect, it, vi } from 'vitest';
import { KlineArchive, mergeArchiveDaily, parseArchiveCsv, parseArchiveIndex } from '../src/market-data/KlineArchive';
import { ArchiveFirstProvider } from '../src/market-data/ArchiveFirstProvider';
import { CachedMarketDataProvider } from '../src/market-data/CachedMarketDataProvider';
import { TimeMapper, regularSessionOpen } from '../src/chart/TimeMapper';
import { getMarketProfile } from '../src/market-data/MarketProfile';

const csv = (year = 2026, price = 100, volume = '1000') => `Date,Open,High,Low,Close,Volume\n${year}-01-02,${price},${price + 1},${price - 1},${price},${volume}\n`;
const index = archiveIndexFixture('AAPL', {2024:csv(2024),2025:csv(2025),2026:csv(2026)});
const now = () => Date.UTC(2026, 10, 4);
const range = { from: Date.UTC(2025, 6, 4) / 1000 };

describe('archive reader C1', () => {
  it.each([
    ['AAPL','2026-01-05','2026-01-06'], ['AAPL','2026-07-06','2026-07-07'],
    ['2330.TW','2026-01-05','2026-01-06'], ['6488.TWO','2026-01-05','2026-01-06'],
    ['^TWOII','2026-01-05','2026-01-06'],
  ])('keeps existing %s daily drawing anchors on %s', (symbol,day,next)=>{
    const data=`Date,Open,High,Low,Close,Volume\n${day},100,101,99,100,1000\n${next},100,101,99,100,1000\n`;
    const profile=getMarketProfile(symbol),bars=parseArchiveCsv(data,symbol,2026).bars;
    const [year,month,date]=day.split('-').map(Number);
    const savedTime=symbol==='^TWOII'?Date.parse(day+'T00:00:00Z')/1000:regularSessionOpen(year!,month!,date!,profile);
    const mapper=new TimeMapper(bars,'1D',0,profile);
    expect(mapper.toLogical(savedTime)).toBe(0);
    expect(bars[0]!.time).toBe(savedTime);
  });
  it('keeps TW flat zero bars with an explicit no-trade flag, separate from unknown volume', () => {
    const data = 'Date,Open,High,Low,Close,Volume\n2026-01-05,100,100,100,100,0\n2026-01-06,100,100,100,100,\n2026-01-07,100,101,98,100,0\n';
    const archive = parseArchiveCsv(data, '6488.TWO', 2026);
    expect(archive.bars.map(bar => bar.noTrade)).toEqual([true, undefined, undefined]);
    expect(archive.missingVolumeAt).toEqual([archive.bars[1]!.time]);
    expect(archive.bars.map(bar => bar.volumeUnknown)).toEqual([undefined, true, undefined]);
    expect(parseArchiveCsv(data, '^TWII', 2026).bars.some(bar => bar.noTrade)).toBe(false);
    expect(parseArchiveCsv(data, 'AAPL', 2026).bars.some(bar => bar.noTrade)).toBe(false);
  });
  it('reuses previous-year CSV in the existing IndexedDB cache across reader instances; current year refreshes on a new day', async () => {
    let clock = now();
    const paths: string[] = [];
    const fetcher = (async (url: RequestInfo | URL) => {
      paths.push(String(url));
      return new Response(String(url).endsWith('.json') ? JSON.stringify(index) : csv(Number(String(url).match(/(\d{4})\.csv/)![1])));
    }) as typeof fetch;
    const options = { fetcher, now: () => clock, cache: { dbName: 'archive-unit-' + crypto.randomUUID() } };
    await new KlineArchive(options).getDaily('AAPL');
    expect(paths.filter(url=>url.endsWith('.csv'))).toHaveLength(3);
    paths.length = 0;
    await new KlineArchive(options).getDaily('AAPL');
    expect(paths.filter(url=>url.endsWith('.csv'))).toHaveLength(0);
    expect(paths).toHaveLength(0); // The index also survived in the existing IndexedDB.
    clock += 86400000;
    paths.length = 0;
    await new KlineArchive(options).getDaily('AAPL');
    expect(paths.filter(url=>url.endsWith('.csv'))).toHaveLength(1);
    expect(paths.filter(url=>url.endsWith('.csv')).at(-1)).toContain('2026.csv');
    expect(paths.filter(url=>url.endsWith('market-closures.json'))).toHaveLength(1);
    expect(paths.filter(url=>url.includes('/index/'))).toHaveLength(1);
  });
  it('reads each symbol index once and only needed year files; de-duplicates simultaneous consumers', async () => {
    const paths: string[] = [];
    const fetcher = vi.fn(async (url: RequestInfo | URL) => {
      const path = String(url).replace('https://archive.test/', ''); paths.push(path);
      if(path==='index/us/NEW.json')return new Response('',{status:404});
      return new Response(path.endsWith('.json') ? JSON.stringify(index) : csv(Number(path.match(/(\d{4})\.csv/)![1])));
    }) as typeof fetch;
    const archive = new KlineArchive({ fetcher, baseUrl: 'https://archive.test/', cache: false, now });
    const [first, second] = await Promise.all([archive.getDaily('AAPL', range), archive.getDaily('AAPL', range)]);
    expect(first?.bars).toEqual(second?.bars);
    expect(paths.sort()).toEqual(['/report/market-closures.json','index/us/AAPL.json', 'us/AAPL/2025.csv', 'us/AAPL/2026.csv']);
    expect(await archive.getDaily('NEW')).toBeNull();
    expect(await archive.getDaily('NEW')).toBeNull();
    expect(paths).toHaveLength(5);
    expect(paths).not.toContain('manifest.json');
  });
  it('year-cache eviction cannot evict the index and trigger another same-day download', async () => {
    const paths: string[] = [];
    const fetcher = (async (url: RequestInfo | URL) => {
      paths.push(String(url));
      return String(url).includes('/index/') ? Response.json(index)
        : new Response(csv(Number(String(url).match(/(\d{4})\.csv/)![1])));
    }) as typeof fetch;
    const options={fetcher,now,cache:{dbName:'index-eviction-'+crypto.randomUUID(),maxEntries:1}};
    await new KlineArchive(options).getDaily('AAPL');
    paths.length=0;
    await new KlineArchive(options).getDaily('AAPL');
    expect(paths.some(path=>path.endsWith('.csv'))).toBe(true); // real year eviction occurred
    expect(paths.filter(path=>path.includes('/index/'))).toEqual([]);
  });
  it('a visitor scanning hundreds of symbols still reuses same-day 404 results', async () => {
    const fetcher=vi.fn(async()=>new Response('',{status:404}));
    const archive=new KlineArchive({fetcher,now,cache:false});
    for(let i=0;i<500;i++) expect(await archive.getDaily(`TEST${i}`)).toBeNull();
    expect(await archive.getDaily('TEST0')).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(500);
  });
  it('caches 404 once per UTC day and never reuses yesterday\'s positive index after removal', async () => {
    let clock = now(), absent = false;
    const paths: string[] = [];
    const fetcher = (async (url: RequestInfo | URL) => {
      paths.push(String(url));
      if (String(url).includes('/index/')) return absent ? new Response('',{status:404}) : Response.json(index);
      return new Response(csv(Number(String(url).match(/(\d{4})\.csv/)![1])));
    }) as typeof fetch;
    const options = { fetcher, now:()=>clock, cache:{dbName:'index-negative-'+crypto.randomUUID()} };
    await new KlineArchive(options).getDaily('AAPL');
    clock += 86400_000; absent = true; paths.length = 0;
    expect(await new KlineArchive(options).getDaily('AAPL')).toBeNull();
    expect(await new KlineArchive(options).getDaily('AAPL')).toBeNull();
    expect(paths).toHaveLength(1);
    expect(paths[0]).toContain('index/us/AAPL.json');
  });
  it('per-symbol indexes use exact membership, encoded filenames, hashes and actual IPO date', async () => {
    const body = csv(2026);
    const sha256 = [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(body)))].map(b => b.toString(16).padStart(2, '0')).join('');
    const m = archiveIndexFixture('^TWII', {2026:body});
    expect(m.years[2026].sha256).toBe(sha256);
    const fetcher = vi.fn(async (url: RequestInfo | URL) => new Response(new URL(String(url), 'https://archive.test/').pathname.endsWith('.json') ? JSON.stringify(m) : body)) as typeof fetch;
    expect((await new KlineArchive({ fetcher, cache: false, now }).getDaily('^TWII'))?.bars).toHaveLength(1);
    expect(vi.mocked(fetcher).mock.calls.map(call => String(call[0]))).toContain('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/tw/%5ETWII/2026.csv');
    expect(vi.mocked(fetcher).mock.calls.map(call => String(call[0]))).toContain('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/index/tw/%255ETWII.json');
    m.years[2026].sha256 = '0'.repeat(64);
    await expect(new KlineArchive({ fetcher, cache: false, now }).getDaily('^TWII')).rejects.toThrow('年度檔');
    expect(vi.mocked(fetcher).mock.calls.filter(([url]) => String(url).includes('/2026.csv?archive-reload='))).toHaveLength(1);
  });
  it('reads public global indexes with validated identity and trading-date keys, without applying a US holiday', async () => {
    const symbol = '^N225';
    const previous = 'Date,Open,High,Low,Close,Volume\n2025-12-30,100,101,99,100,0\n';
    const current = 'Date,Open,High,Low,Close,Volume\n2026-07-03,101,105,100,104,\n';
    const manifest = archiveIndexFixture(symbol, { 2024: csv(2024), 2025: previous, 2026: current }, 'global');
    const paths: string[] = [];
    const fetcher: typeof fetch = async input => {
      const path = new URL(String(input)).pathname;
      paths.push(path);
      if (path === '/index/global/%255EN225.json') return Response.json(manifest);
      if (path === '/global/%5EN225/2025.csv') return new Response(previous);
      if (path === '/global/%5EN225/2026.csv') return new Response(current);
      return new Response(null, { status: 404 });
    };
    const archive = new KlineArchive({ fetcher, baseUrl: 'https://archive.test/', cache: false, now });
    expect(parseArchiveIndex(manifest, symbol)?.path).toBe('global/%5EN225');
    expect(() => parseArchiveIndex({ ...manifest, market: 'us' }, symbol)).toThrow('路徑');
    expect(() => parseArchiveIndex({ ...manifest, path: 'global/%5EFTSE' }, symbol)).toThrow('路徑');
    expect(() => parseArchiveIndex({ ...manifest, symbol: '^FTSE' }, symbol)).toThrow('身分');
    expect(await archive.getDaily(symbol)).toBeNull(); // workspace route untouched
    const result = await archive.getGlobalIndexDaily(symbol, { from: Date.UTC(2025, 11, 1) / 1000, to: Date.UTC(2026, 6, 3) / 1000 });
    expect(result?.bars.map(bar => bar.time)).toEqual([Date.UTC(2025, 11, 30) / 1000, Date.UTC(2026, 6, 3) / 1000]);
    expect(result?.missingVolumeAt).toEqual([Date.UTC(2026, 6, 3) / 1000]);
    expect(result?.archive).toMatchObject({ lastDate: '2026-07-03', incomplete: false });
    expect(paths.sort()).toEqual(['/global/%5EN225/2025.csv', '/global/%5EN225/2026.csv', '/index/global/%255EN225.json']);
  });

  it('keeps partial available history when an older year is missing; retries failed files', async () => {
    let fail = true;
    const fetcher = vi.fn(async (url: RequestInfo | URL) => new Response(String(url).endsWith('.json') ? JSON.stringify(index)
      : String(url).endsWith('2026.csv') || !fail ? csv(Number(String(url).match(/(\d{4})\.csv/)![1])) : '', { status: String(url).endsWith('.json') || String(url).endsWith('2026.csv') || !fail ? 200 : 404 })) as typeof fetch;
    const archive = new KlineArchive({ fetcher, cache: false, now });
    const first = await archive.getDaily('AAPL');
    expect(first?.bars).toHaveLength(1); expect(first?.source).toContain('部分年度');
    fail = false;
    expect((await archive.getDaily('AAPL'))?.bars).toHaveLength(3);
  });
  it.each(['index', 'csv'] as const)('recovers the ZTS year when the branch %s is from a different revision', async stale => {
    // Equivalent to the 2026-11-23 / 2026-11-24 publication: the old revision lacks the newest session.
    const olderCsv = 'Date,Open,High,Low,Close,Volume\n2026-11-23,79.67,80.12,79.11,79.94,3029400\n';
    const latestCsv = olderCsv + '2026-11-24,80.04,82.36,79.85,81.47,3285400\n';
    const oldIndex = archiveIndexFixture('ZTS', { 2025: csv(2025), 2026: olderCsv });
    const latestIndex = archiveIndexFixture('ZTS', { 2025: csv(2025), 2026: latestCsv });
    const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), 'https://archive.test/').pathname;
      if (path.endsWith('market-closures.json')) return new Response(null, { status: 404 });
      const refreshed = init?.cache === 'reload';
      if (path.endsWith('.json')) return Response.json(stale === 'index' && !refreshed ? oldIndex : latestIndex);
      return new Response(path.endsWith('2025.csv') ? csv(2025) : stale === 'csv' && !refreshed ? olderCsv : latestCsv);
    });
    const options = { fetcher, now, cache: { dbName: `archive-zts-${crypto.randomUUID()}` } };
    const archive = new KlineArchive(options);
    const result = await archive.getDaily('ZTS');
    expect(result?.bars).toHaveLength(3);
    expect(result?.archive).toEqual({ lastDate: '2026-11-24', status: 'archive', incomplete: false });
    const reloads = fetcher.mock.calls.filter(([, init]) => init?.cache === 'reload');
    expect(reloads.map(([input]) => new URL(String(input)).pathname.split('/').at(-1))).toEqual(['ZTS.json', '2026.csv']);
    expect(reloads.every(([input]) => new URL(String(input)).search.length > 0)).toBe(true);
    fetcher.mockClear();
    expect((await new KlineArchive(options).getDaily('ZTS'))?.bars).toHaveLength(3);
    expect(fetcher).not.toHaveBeenCalled();
  });
  it('does not cache a partial chart when an annual file is temporarily unavailable', async () => {
    let unavailable = true;
    const fetcher: typeof fetch = async input => {
      const path = new URL(String(input), 'https://archive.test/').pathname;
      if (path.endsWith('market-closures.json')) return new Response(null, { status: 404 });
      if (path.endsWith('.json')) return Response.json(index);
      if (unavailable && path.endsWith('/2026.csv')) return new Response(null, { status: 503 });
      return new Response(csv(Number(path.match(/(\d{4})\.csv/)![1])));
    };
    const archive = new KlineArchive({ fetcher, now, cache: false });
    const unexpected = async () => { throw new Error('Unexpected fallback'); };
    const provider = new ArchiveFirstProvider({ id: 'archive-test', supportedTimeframes: ['1D'], getBars: unexpected, getQuote: unexpected }, archive);
    const cache = new CachedMarketDataProvider(provider, { dbName: `archive-chart-${crypto.randomUUID()}`, now, ttlMs: 86400_000 });
    expect((await cache.getBars('AAPL', '1D')).archive?.incomplete).toBe(true);
    unavailable = false;
    expect((await cache.getBars('AAPL', '1D')).bars).toHaveLength(3);
    await cache.close();
  });
  it('rejects bad dates, year mismatch and headers, distinguishes unknown from zero shares', () => {
    expect(parseArchiveCsv(csv(2026, 100, ''), 'AAPL', 2026).missingVolumeAt).toHaveLength(1);
    expect(parseArchiveCsv(csv(2026, 100, '0'), 'AAPL', 2026).missingVolumeAt).toHaveLength(0);
    expect(parseArchiveCsv(csv(2026), '2330.TW', 2026).bars[0]?.volume).toBe(1000);
    expect(() => parseArchiveCsv(csv(2026), 'AAPL', 2025)).toThrow('日期');
    expect(() => parseArchiveCsv(csv().replace('01-02', '02-30'), 'AAPL', 2026)).toThrow('日期');
    expect(() => parseArchiveCsv(csv().replace('Volume', 'Shares'), 'AAPL', 2026)).toThrow('欄位');
    expect(() => parseArchiveCsv(csv().replace(',101,99,', ',1,99,'), 'AAPL', 2026)).toThrow('有效');
  });
  it('compares dates across timestamp conventions; archives win small differences, splits never join price bases', () => {
    const old = parseArchiveCsv(csv(), 'AAPL', 2026).bars;
    const shifted = { ...old[0]!, time: Date.parse('2026-01-02T00:00:00Z')/1000, close: 100.01 };
    expect(mergeArchiveDaily(old, [shifted], 'AAPL')).toEqual({ bars: old, splitMismatch: false });
    const split = { ...shifted, open: 50, high: 51, low: 49, close: 50 };
    // A single overlap, even with a large price change, is not enough evidence.
    expect(mergeArchiveDaily(old, [split], 'AAPL')).toEqual({ bars: old, splitMismatch: false });
    const next = { ...old[0]!, time: old[0]!.time + 86400 };
    expect(mergeArchiveDaily(old, [next], 'AAPL').bars).toHaveLength(2);
  });
  it.each(splitSnapshots.symbols)('retains the full overlapping archive for real $symbol snapshot rows', ({ symbol, archive, local }) => {
    const archived = parseArchiveCsv(archive, symbol, 2026).bars;
    const recent = parseArchiveCsv(local, symbol, 2026).bars;
    expect(archived.length).toBeGreaterThanOrEqual(20);
    const oldByTime = new Map(archived.map(bar => [bar.time, bar]));
    const oldRule = recent.some(bar => {
      const baseline = oldByTime.get(bar.time);
      return baseline && (['open', 'high', 'low', 'close'] as const).some(field => Math.abs(bar[field] / baseline[field] - 1) > 0.02);
    });
    expect(oldRule).toBe(true);
    expect(mergeArchiveDaily(archived, recent, symbol, undefined, new Set())).toEqual({ bars: archived, splitMismatch: false });
  });
  // Synthetic OHLC fixtures reproduce the rounded close-ratio clusters from
  // the #348 pinned 11/24–25 archive/local snapshot comparison, not live data.
  const sessions = Array.from({ length: 40 }, (_, i) => new Date(Date.UTC(2026, 9, 12 + i, 12)))
    .filter(day => day.getUTCDay() !== 0 && day.getUTCDay() !== 6);
  const sample = (count: number) => sessions.slice(0, count).map((day, i) => {
    const close = 100 + i;
    return { time: day.getTime() / 1000, open: close, high: close * 1.02, low: close * 0.98, close, volume: 1000 };
  });
  const scale = (bar: ReturnType<typeof sample>[number], ratio: number) => ({
    ...bar, open: bar.open * ratio, high: bar.high * ratio, low: bar.low * ratio, close: bar.close * ratio,
  });
  it.each([
    ['AAPL', 22, 0, 1], ['SNDK', 23, 8, 8],
    ['1808.TW', 21, 7, 1.25], ['2025.TW', 22, 1, 0.95771], ['2063.TWO', 21, 13, 0.90909],
    ['3714.TW', 20, 7, 1.84485], ['4207.TWO', 20, 6, 1.05263], ['4534.TWO', 20, 7, 1.26167],
    ['5355.TWO', 20, 6, 2.14352], ['5475.TWO', 22, 5, 0.97637],
    ['6225.TW', 22, 0, 1], ['6282.TW', 22, 0, 1], ['8176.TWO', 20, 6, 1.19901],
    ['ZTS', 22, 0, 1],
  ] as const)('keeps archive for %s snapshot-shaped discrepancies', (symbol, count, changed, ratio) => {
    const old = sample(count);
    const recent = old.map((bar, i) => scale(bar, i < changed ? ratio : 1));
    if (symbol === 'AAPL') recent[0]!.low *= 0.976632;
    if (symbol === '6225.TW') recent[0]!.high *= 1.020151;
    if (symbol === '6282.TW') recent[0]!.low *= 0.979198;
    expect(mergeArchiveDaily(old, recent, symbol, undefined, new Set())).toEqual({ bars: old, splitMismatch: false });
  });
  it.each([0.5, 10, 1.15, 1 / 1.15])('replaces the whole history for consistent %sx splits despite one noisy session', ratio => {
    const old = sample(5);
    const recent = old.map(bar => scale(bar, ratio));
    recent[4] = old[4]!;
    expect(mergeArchiveDaily(old, recent, 'AAPL', undefined, new Set())).toEqual({ bars: recent, splitMismatch: true });
  });
  it('does not count repeated intraday updates as independent sessions or compare beyond the archive cutoff', () => {
    const old = sample(5), recent = old.map(bar => scale(bar, 0.5));
    const duplicate = Array.from({ length: 5 }, (_, i) => ({ ...recent[0]!, time: recent[0]!.time + i * 60 }));
    expect(mergeArchiveDaily(old, duplicate, 'AAPL', undefined, new Set()).splitMismatch).toBe(false);
    expect(mergeArchiveDaily(old, recent, 'AAPL', '2026-10-15', new Set()).splitMismatch).toBe(false);
    expect(mergeArchiveDaily(old, recent.slice(0, 4), 'AAPL', undefined, new Set()).splitMismatch).toBe(false);
  });
  it('does not mistake a widespread but small dividend adjustment for a split', () => {
    const old = sample(10);
    expect(mergeArchiveDaily(old, old.map(bar => scale(bar, 0.92)), 'AAPL', undefined, new Set()).splitMismatch).toBe(false);
  });
  it.each([[4, 0.5], [10, 1.1], [10, 1 / 1.1]])('withholds an incompatible continuation with %i overlaps at %sx', (count, ratio) => {
    const bars = sample(count + 1);
    const old = bars.slice(0, -1);
    const recent = bars.map(bar => scale(bar, ratio));
    expect(mergeArchiveDaily(old, recent, 'AAPL', undefined, new Set())).toEqual({ bars: old, splitMismatch: false, withheldRecent: true });
  });
  it('does not fill across two different bases when the overlap straddles a split', () => {
    const bars = sample(12);
    const recent = bars.map((bar, i) => scale(bar, i < 6 ? 0.5 : 1));
    const old = bars.slice(0, -1).filter((_, i) => i !== 3 && i !== 8);
    expect(mergeArchiveDaily(old, recent, 'AAPL', undefined, new Set())).toEqual({
      bars: bars.filter((_, i) => i !== 3), splitMismatch: false, withheldRecent: true,
    });
  });
  it('symbol index unavailable fails explicitly; aborting one consumer leaves shared requests usable', async () => {
    const archive = new KlineArchive({ fetcher: async () => new Response('', { status: 503 }), cache: false });
    await expect(archive.getDaily('AAPL')).rejects.toThrow('HTTP 503');
    const controller = new AbortController(); controller.abort();
    await expect(archive.getDaily('AAPL', undefined, controller.signal)).rejects.toThrow();
  });
});
