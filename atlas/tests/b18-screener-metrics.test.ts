import { describe, expect, it } from 'vitest';
import { parseGrowthRecord, type GrowthFile, type GrowthRecord } from '../src/fundamentals/GrowthProvider';
import { groupItemSchema } from '../src/report/schema';
import { metric } from '../src/ui/MarketColumns';
import { rowMaDistance } from '../src/pages/ScreenerResultRow';
import { presentQuarterlyEps } from '../src/pages/screenerEps';
import { filterAndSortItems, SORT_LABELS } from '../src/pages/screenerItems';

const record = (rate: number): GrowthRecord => parseGrowthRecord({ epsYoY: [rate] })!;
const row = (symbol: string, sma: number, ema: number | null) => groupItemSchema.parse({
  symbol, name: symbol, close: 99.5, maValues: { 20: 100 }, maList: [20],
  metrics: { ma: { 20: sma }, ema20: ema },
});

describe('Batch 18 screener metric semantics', () => {
  it('keeps the mobile and desktop SMA20 value identical but sorts explicitly by EMA20', () => {
    const a = row('A', -0.6, 1.1), b = row('B', 1, -1.2), absent = row('MISSING', 5, null);
    expect(metric(a, 'ma')).toBe(-0.6);
    expect(rowMaDistance(a, 20)).toBe(-0.6);
    expect(SORT_LABELS.ma).toContain('EMA20');
    expect(filterAndSortItems([b, absent, a], '', 'ma').map(item => item.symbol)).toEqual(['A', 'B', 'MISSING']);
  });

  it('does not let tiny EPS bases or explosive gains dominate and never infers source numbers', () => {
    const extreme = record(28000);
    const low: GrowthRecord = { ...record(50), epsLatestPair: { current: 0.09, prior: 0.06, basis: 'diluted' } };
    expect(presentQuarterlyEps(extreme)).toMatchObject({ label: '>999%', detail: expect.stringContaining('未提供') });
    expect(presentQuarterlyEps(low)).toMatchObject({ label: '基期過低', detail: expect.stringContaining('本季 EPS 0.09、去年同季 EPS 0.06') });
    expect(presentQuarterlyEps({ ...record(999), epsLatestPair: { current: 1.099, prior: 0.1, basis: 'basic' } }).exceptional).toBe(false);
    const growth: GrowthFile = { generatedAt: null, source: null,
      items: new Map([['TINY', low], ['HUGE', extreme], ['NORMAL', record(20)]]) };
    expect(filterAndSortItems([row('TINY', 1, 1), row('HUGE', 1, 1), row('NORMAL', 1, 1)], '', 'eps', { growth })
      .map(item => item.symbol)).toEqual(['NORMAL', 'TINY', 'HUGE']);
    expect(extreme.epsYoY[0]).toBe(28000);
  });
});
