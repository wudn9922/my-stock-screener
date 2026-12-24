import { describe, expect, it } from 'vitest';
import { activeChips, applyFilters, parseFilters, removeFilter, serializeFilters } from '../src/pages/screenerFilters';
import { insiderBuysFor, parseInsiderBuys } from '../src/report/insiderBuys';
import { groupItemSchema } from '../src/report/schema';

const day = '2026-11-27';
const insiders = ['A', 'B', 'C'].map(name => ({ name, title: 'Director', amount: 450, lastDate: day }));
const report = { version: 1, source: 'SEC Form 4', asOf: day, stocks: {
  'BRK-B': { insiderCount: 3, totalAmount: 1350, lastDate: day, clusterBuy: true, insiders },
  NVDA: { insiderCount: 1, totalAmount: 450, lastDate: day, clusterBuy: false, insiders: insiders.slice(0, 1) },
} };

describe('SEC insider buys', () => {
  it('validates the complete snapshot and matches aliases without treating availability as a purchase', () => {
    expect(insiderBuysFor(parseInsiderBuys(report), 'BRK.B')?.clusterBuy).toBe(true);
    expect(insiderBuysFor(parseInsiderBuys(report), 'AAPL')).toBeNull();
    expect(parseInsiderBuys({ ...report, asOf: '2026-02-30' })).toBeNull();
    expect(parseInsiderBuys({ ...report, stocks: {} })).not.toBeNull();
    expect(parseInsiderBuys({ ...report, stocks: { NVDA: { ...report.stocks.NVDA, clusterBuy: true } } })).toBeNull();
  });
  it('retains an explicit partial filing window and refuses future or impossible coverage', () => {
    const coverage = { partialWindow: true, from: '2026-10-30', through: day, targetDate: day,
      coveredTradingDays: 20, expectedTradingDays: 21, coverageRatio: 20 / 21 };
    const snapshot = { ...report, incomplete: true, coverage };
    expect(parseInsiderBuys(snapshot)?.coverage).toEqual(coverage);
    expect(parseInsiderBuys({ ...snapshot, coverage: { ...coverage, through: '2026-12-01' } })).toBeNull();
    expect(parseInsiderBuys({ ...snapshot, coverage: { ...coverage, coveredTradingDays: 22 } })).toBeNull();
    expect(parseInsiderBuys({ ...report, coverage })).toBeNull();
  });
  it('serializes, removes, and applies the US-only filter, failing closed without a report', () => {
    const state = parseFilters('ib:1');
    const items = ['BRK.B', 'NVDA', 'AAPL'].map(symbol => groupItemSchema.parse({ symbol, name: symbol, status: 'matched', close: 10, changePct: 0 }));
    const file = parseInsiderBuys(report);
    expect(serializeFilters(state)).toBe('ib:1');
    expect(activeChips(state)[0]?.label).toBe('近 30 天內部人集體買進');
    expect(serializeFilters(removeFilter(state, 'insiderCluster'))).toBe('');
    expect(applyFilters(items, state, { market: 'US', insiderBuys: file }).map(row => row.symbol)).toEqual(['BRK.B']);
    expect(applyFilters(items, state, { market: 'US', insiderBuys: null })).toEqual([]);
    const partial = parseInsiderBuys({ ...report, incomplete: true });
    expect(partial?.incomplete).toBe(true);
    expect(applyFilters(items, state, { market: 'US', insiderBuys: partial })).toEqual([]);
    expect(applyFilters(items, state, { market: 'TW', insiderBuys: file })).toEqual([]);
  });
});
