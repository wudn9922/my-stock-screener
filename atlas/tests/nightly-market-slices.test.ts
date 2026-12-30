import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { stockRs } from '../src/pages/relativeStrength';
import { dataHealth } from '../src/report/dataHealth';
import { loadNightlyMarketSlices, parseNightlyMarketSlices } from '../src/report/nightlyMarketSlices';
import { parseUniverse } from '../src/report/universe';
import { HealthEntryRow } from '../src/ui/DataHealthPanel';

const asOf = '2026-12-15';
const slice = { version: 1, asOf, breadth: {}, breakoutWarning: {}, rs: {
  benchmark: '^TWII', ranks: { '2330.TW': 80, '6488.TWO': 75 },
} };

describe('published nightly Taiwan market indicators', () => {
  it('uses only exact newer Taiwan rankings, never overrides fresher canonical or US values', () => {
    const base = parseUniverse({
      version: 1, fields: ['symbol', 'close', 'asOf', 'rsRank'],
      markets: {
        TW: { benchmark: '^TWII', scope: 'full', asOf: '2026-12-14', rows: [['2330.TW', 1900, '2026-12-14', 71]] },
        US: { benchmark: 'SPY', scope: 'full', asOf, rows: [['NVDA', 200, asOf, 60]] },
      },
    });
    if (base.status !== 'ok') throw new Error('Invalid universe fixture');
    const nightlyRs = parseNightlyMarketSlices(slice)!;
    const updated = { ...base.universe, nightlyRs };
    expect(stockRs(updated, '2330.TW')).toEqual({ rank: 80, date: asOf, benchmark: '^TWII', stale: false });
    expect(stockRs(updated, '6488.TWO')).toMatchObject({ rank: 75, date: asOf });
    expect(stockRs(updated, 'NVDA')).toMatchObject({ rank: 60, date: asOf });
    expect(stockRs({ ...updated, nightlyRs: { ...nightlyRs, asOf: '2026-12-13' } }, '2330.TW'))
      .toMatchObject({ rank: 71, date: '2026-12-14' });
  });

  it.each([
    ['2026-12-15T17:22:13.456+00:00', '2026/12/16 01:22'],
    [undefined, '更新時間未知'],
    ['2026-12-16', '更新時間未知'],
  ])('shows actual nightly generation time separately from the data day (%s)', async (generatedAt, time) => {
    const fetcher = vi.fn().mockResolvedValue(Response.json({ ...slice, generatedAt }));
    vi.stubGlobal('fetch', fetcher);
    try {
      await expect(loadNightlyMarketSlices(true)).resolves.toMatchObject({ asOf });
      expect(fetcher).toHaveBeenCalledTimes(1);
      const entry = dataHealth.getSnapshot().find(row => row.id === 'optional:晚間市場指標');
      if (!entry) throw new Error('Nightly market data health record missing');
      expect(entry).toMatchObject({
        date: generatedAt?.includes('T') ? generatedAt : null,
        source: '台股全市場 · 寬度、突破、相對強弱',
        detail: `資料日 ${asOf}`,
      });
      const html = renderToStaticMarkup(createElement(HealthEntryRow, { entry }));
      expect(html).toContain(`${time} · 台股全市場 · 寬度、突破、相對強弱`);
      expect(html).toContain(`資料日 ${asOf}`);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('rejects malformed or out-of-range ranking evidence', () => {
    expect(parseNightlyMarketSlices(slice)?.asOf).toBe(asOf);
    expect(parseNightlyMarketSlices({ ...slice, rs: { ...slice.rs, ranks: { '2330.TW': 100 } } })).toBeNull();
    expect(parseNightlyMarketSlices({ ...slice, asOf: '20261215' })).toBeNull();
  });
});
