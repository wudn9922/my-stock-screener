import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { peerExclusion, peerFigures, selectedPeerMedians } from '../src/fundamentals/peerComparison';

function figures(symbol: string, change: number, { currency = 'USD', date = '2025-09-27', actual,
  market = 'US', margin = 20, equity: previousEquity = 10 }: {
  currency?: string; date?: string; actual?: string; market?: 'US' | 'TW';
  margin?: number | null; equity?: number | null;
} = {}) {
  const data = parseFinancials({
    version: 1, symbol, market, currency,
    annual: {
      end: ['2024-09-28', date], ...(actual ? { secEnd: [null, actual] } : {}),
      values: {
        revenue: [100, 100 + change], epsDiluted: [100, 100 + change],
        grossProfit: [20, margin == null ? null : (100 + change) * margin / 100],
        netIncome: [2, 3], equity: [previousEquity, 15],
      },
    },
  });
  if (data.status !== 'ok') throw new Error(data.message);
  return peerFigures(data.data, 'annual');
}

describe('selected-peer median', () => {
  it('counts distinct peers, excludes the target, and averages the middle two of four', () => {
    const target = figures('AAPL', 900);
    const peers = [figures('AAA', 40), figures('BBB', 10), figures('CCC', 30), figures('DDD', 0)];
    const median = selectedPeerMedians(target, [target, ...peers, peers[2]!])[0]!;
    expect(median.n).toBe(4);
    expect(median.value).toBeCloseTo(20);
    const odd = selectedPeerMedians(target, peers.slice(1))[0]!;
    expect(odd.n).toBe(3);
    expect(odd.value).toBeCloseTo(10);
  });

  it('uses actual period ends with a 14-day boundary and counts separately per metric', () => {
    const target = figures('AAPL', 99, { actual: '2025-09-26' });
    const peers = [
      figures('AAA', 10, { actual: '2025-10-10', margin: 15 }),
      figures('BBB', 20, { margin: 10 }),
      figures('CCC', 30, { currency: 'EUR', margin: 30 }),
      figures('DDD', 600, { actual: '2025-10-11', margin: 90 }),
      figures('2330.TW', 999, { market: 'TW', currency: 'USD', margin: 80 }),
      { ...figures('EEE', 999, { margin: 80 }), kind: 'quarterly' as const },
    ];
    const [revenueGrowth, epsGrowth, grossMargin, operatingMargin] = selectedPeerMedians(target, peers);
    expect(revenueGrowth?.n).toBe(3);
    expect(revenueGrowth?.value).toBeCloseTo(20);
    expect(epsGrowth).toEqual(revenueGrowth);
    expect(peerExclusion(target, peers[3]!)).toContain('14 天');
    expect(peerExclusion(target, peers[4]!)).toBe('市場不同');
    expect(grossMargin).toEqual({ n: 3, value: 15 });
    expect(operatingMargin).toEqual({ n: 0, value: null });
  });

  it('does not treat missing, invalid, or approximate values as zero; an unknown comparison period has no sample', () => {
    const target = figures('AAPL', 6);
    const aaa = figures('AAA', 10, { margin: null, equity: null });
    const bbb = figures('BBB', 20);
    const ccc = figures('CCC', -5);
    ccc.figures[2]!.value = Number.NaN;
    const medians = selectedPeerMedians(target, [aaa, bbb, ccc, { ...figures('DDD', 30), comparisonEnd: null }]);
    expect(medians[0]!.value).toBeCloseTo(10);
    expect(medians[2]).toEqual({ n: 1, value: null });
    expect(medians[4]).toEqual({ n: 2, value: null });
    expect(selectedPeerMedians({ ...target, comparisonEnd: null }, [aaa, bbb, ccc])[0]).toEqual({ n: 0, value: null });
    expect(selectedPeerMedians({ ...target, currency: 'XXX' }, [{ ...aaa, currency: 'XXX' }])[0]).toEqual({ n: 1, value: null });
  });
});

it('uses three June quarters rather than the peers’ September quarters; the YoY base follows actual SEC dates', () => {
  function history(symbol: string, change: number, september: boolean) {
    const ends = ['2024-06-30', '2024-09-30', '2025-06-30', ...(september ? ['2025-09-30'] : [])];
    const parsed = parseFinancials({
      version: 1, market: 'US', currency: 'USD', symbol,
      annual: { end: [], values: {} },
      quarterly: { end: ends, secEnd: ['2024-06-28', '2024-09-27', '2025-06-27', ...(september ? ['2025-09-26'] : [])],
        values: { revenue: [100, 200, 100 + change, ...(september ? [900] : [])] } },
    });
    if (parsed.status !== 'ok') throw new Error(parsed.message);
    return parsed.data;
  }
  const focal = peerFigures(history('AAPL', 1, false), 'quarterly');
  const aligned = ['AAA', 'BBB', 'CCC'].map((s, i) => peerFigures(history(s, 10 * (i + 1), true), 'quarterly', focal.comparisonEnd));
  expect(aligned.map((peer) => peer.date)).toEqual(Array(3).fill('2025-06-30'));
  expect(aligned[0]?.figures[0]).toMatchObject({ baseEnd: '2024-06-28' });
  expect(aligned[0]?.comparisonEnd).toBe('2025-06-27');
  const growth = selectedPeerMedians(focal, aligned)[0]!;
  expect(growth.n).toBe(3);
  expect(growth.value).toBeCloseTo(20);
});
