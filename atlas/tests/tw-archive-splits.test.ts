import { describe, expect, it, vi } from 'vitest';
import witness from '../../tests/fixtures/kline-daily-tw-split-witness.json';
import { KlineArchive, parseArchiveCsv } from '../src/market-data/KlineArchive';
import { adjustTwArchiveBars, loadTwArchiveSplits, TW_SPLIT_RETRY_MS } from '../src/market-data/TwArchiveSplits';
import { archiveIndexFixture } from './fixtures/archive-index';

const symbol = '6949.TW';
const raw = 'Date,Open,High,Low,Close,Volume\n' + witness.bars[symbol].map(row => row.join(',')).join('\n') + '\n';
const factor = {
  effectiveDate: '2026-09-07', preDate: '2026-08-26', throughDate: '2026-08-31',
  priceFactor: .05, preClose: 1490, postClose: 67.1,
};
const latest = Date.parse('2026-12-04T21:00:00Z');

describe('official TW archive factors', () => {
  it('uses witnesses from the real archive rows and cannot scale them twice', () => {
    const bars = parseArchiveCsv(raw, symbol, 2026).bars;
    const old = bars.findIndex(row => row.close === factor.preClose && row.volume > 0);
    const adjusted = adjustTwArchiveBars(bars, symbol, [factor]);
    expect(adjusted[old]!.close).toBeCloseTo(74.5);
    expect(adjusted[old]!.volume).toBe(bars[old]!.volume * 20);
    expect(bars[old]!.close).toBe(1490);
    expect(adjustTwArchiveBars(adjusted, symbol, [factor])).toBe(adjusted);
    const partial = bars.filter(row => row.close !== factor.postClose);
    expect(adjustTwArchiveBars(partial, symbol, [factor])).toBe(partial);
    expect(adjustTwArchiveBars(bars, 'UNVERIFIED.TW', undefined)).toBe(bars);
  });

  it('returns the corrected series before chart range filtering or aggregation', async () => {
    const index = archiveIndexFixture(symbol, { 2026: raw });
    const fetcher = vi.fn(async (url: RequestInfo | URL) => {
      const path = String(url);
      if (path.includes('/index/')) return Response.json(index);
      if (path.endsWith('/2026.csv')) return new Response(raw);
      if (path.endsWith('tw-split-factors.json')) return Response.json({
        version: 1, symbols: { [symbol]: [factor] },
      });
      return new Response(null, { status: 404 });
    }) as typeof fetch;
    const archive = new KlineArchive({ fetcher, baseUrl: 'https://archive.test/', cache: false, now: () => latest });
    const result = await archive.getDaily(symbol);
    expect(result?.bars.some(bar => bar.close === 1490)).toBe(false);
    expect(result?.bars.some(bar => bar.close === 74.5 && bar.volume > 0)).toBe(true);
    expect(result?.bars.some(bar => bar.close === 67.1 && bar.volume > 0)).toBe(true);
  });

  it('retries a failed catalog read later the same day instead of caching the failure', async () => {
    const body = { version: 1, symbols: { [symbol]: [factor] } };
    let fail = true;
    const fetcher = vi.fn(async () => fail
      ? new Response('missing', { status: 404 })
      : new Response(JSON.stringify(body), { status: 200 })) as unknown as typeof fetch;
    expect(await loadTwArchiveSplits(fetcher, latest)).toEqual({});
    fail = false;
    expect(await loadTwArchiveSplits(fetcher, latest + 1000)).toEqual({});
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(await loadTwArchiveSplits(fetcher, latest + TW_SPLIT_RETRY_MS)).toEqual(body.symbols);
    expect(await loadTwArchiveSplits(fetcher, latest + 2 * TW_SPLIT_RETRY_MS)).toEqual(body.symbols);
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});

describe('cross-year proof-only reads', () => {
  const header = 'Date,Open,High,Low,Close,Volume\n';
  const old = header + '2025-12-30,100,100,100,100,1000\n';
  const fresh = header + '2026-01-02,100,100,100,100,0\n2026-01-05,50,50,50,50,1000\n';
  const split = { preDate: '2025-12-30', throughDate: '2026-01-02', effectiveDate: '2026-01-05',
    priceFactor: .5, preClose: 100, postClose: 50 };
  function reader(which = symbol, mode = 'ok') {
    const index = archiveIndexFixture(which, { 2025: old, 2026: fresh });
    const fetcher = vi.fn(async (url: RequestInfo | URL) => {
      const path = String(url).split('?')[0]!;
      if (path.includes('/index/')) return Response.json(index);
      if (path.endsWith('2025.csv')) {
        if (mode === 'missing') return new Response(null, { status: 404 });
        return new Response(mode === 'bad-hash' ? old.replace('1000', '9999') : old);
      }
      if (path.endsWith('2026.csv')) return new Response(fresh);
      if (mode === 'closed' && path.endsWith('market-closures.json')) return Response.json({
        version: 1, threshold: .95, markets: { tw: { closedSessions: [{ date: '2026-01-02',
          reasons: ['exchange-calendar-closed'], calendar: 'XTAI', calendarSession: false,
          observedSymbols: 0, positiveVolumeSymbols: 0, flatZeroSymbols: 0, eligibleSymbols: 0,
          unknownVolumeSymbols: 0, flatZeroShare: null, coverageReference: 0 }] } },
      });
      if (path.endsWith('tw-split-factors.json')) return Response.json({ version: 1,
        symbols: { [symbol]: [{ ...split, preClose: mode === 'wrong-price' ? 101 : 100 }] } });
      return new Response(null, { status: 404 });
    });
    return { archive: new KlineArchive({ fetcher, cache: false, now: () => latest }), fetcher };
  }
  const january = { from: Date.UTC(2026, 0, 1) / 1000, to: Date.UTC(2026, 0, 6) / 1000 };
  it('projects a Jan 1 window using December without returning it, and vice versa', async () => {
    const { archive, fetcher } = reader();
    const result = await archive.getDaily(symbol, january);
    expect(result?.bars.map(b => [b.close, b.volume])).toEqual([[50, 0], [50, 1000]]);
    expect(result?.archive?.incomplete).toBe(false);
    expect(fetcher.mock.calls.filter(([url]) => String(url).includes('2025.csv'))).toHaveLength(1);
    const december = await reader().archive.getDaily(symbol, { to: january.from - 1 });
    expect(december?.bars.map(b => [b.close, b.volume])).toEqual([[50, 2000]]);
  });
  it.each(['bad-hash', 'missing', 'wrong-price'])('preserves raw output without a valid witness: %s', async mode => {
    const { archive, fetcher } = reader(symbol, mode);
    const result = await archive.getDaily(symbol, january);
    expect(result?.bars.map(b => b.close)).toEqual([100, 50]);
    expect(result?.archive?.incomplete).toBe(false);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes('archive-reload='))).toBe(false);
  });
  it('marks a failed requested year incomplete and retries only a requested hash mismatch', async () => {
    const { archive, fetcher } = reader(symbol, 'bad-hash');
    const result = await archive.getDaily(symbol);
    expect(result?.archive?.incomplete).toBe(true);
    expect(result?.bars.map(b => b.close)).toEqual([100, 50]);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes('2025.csv?archive-reload='))).toBe(true);
  });
  it('ignores closed rows before deciding whether another witness year is relevant', async () => {
    const { archive, fetcher } = reader(symbol, 'closed');
    const result = await archive.getDaily(symbol, january);
    expect(result?.bars.map(b => b.close)).toEqual([50]);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes('2025.csv'))).toBe(false);
  });
  it.each([symbol, 'OTHER', '0050.TW'])('does not fetch an unrelated witness year for %s', async which => {
    const { archive, fetcher } = reader(which);
    const range = which === symbol ? { from: Date.UTC(2026, 0, 5) / 1000 } : january;
    await archive.getDaily(which, range);
    expect(fetcher.mock.calls.some(([url]) => String(url).includes('2025.csv'))).toBe(false);
  });
});
