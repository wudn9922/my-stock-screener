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
