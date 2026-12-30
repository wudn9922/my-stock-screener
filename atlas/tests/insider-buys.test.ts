import { describe, expect, it } from 'vitest';
import { activeChips, applyFilters, filterAvailability, parseFilters, removeFilter, serializeFilters } from '../src/pages/screenerFilters';
import { insiderBuysFor, insiderClusterStatus, parseInsiderBuys } from '../src/report/insiderBuys';
import { groupItemSchema } from '../src/report/schema';
import { createWatchlist, evaluateWatchlist } from '../src/watchlists/model';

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


const coverage = {
  status: 'limited', reason: null, expectedIndexDays: 63, readIndexDays: 63, missingIndexDates: [],
  indexedFilings: 1000, unavailableFilings: 4, unattributedFilings: 3, unconfirmedSymbols: ['AAPL'],
};
const candidates = ['AAPL', 'BRK.B', 'NVDA'].map(symbol => groupItemSchema.parse({
  symbol, name: symbol, status: 'matched', close: 10, changePct: 0,
}));
const cluster = parseFilters('ib:1');
const withCoverage = (filterCoverage: unknown) => parseInsiderBuys({
  ...report, incomplete: true, filterCoverage,
  stocks: { ...report.stocks, AAPL: report.stocks['BRK-B'] },
});

describe('SEC index coverage and bounded filing exceptions', () => {
  it('keeps verified peers while excluding the unconfirmed issuer even if it has three buyers', () => {
    const partial = withCoverage(coverage);
    expect(partial?.filterCoverage).toEqual(coverage);
    const context = { market: 'US', insiderBuys: partial } as const;
    expect(filterAvailability(candidates, context).insiderCluster).toBeNull();
    expect(applyFilters(candidates, cluster, context).map(row => row.symbol)).toEqual(['BRK.B']);
    expect(insiderClusterStatus(partial, 'AAPL')).toBeNull();
    expect(insiderClusterStatus(partial, 'NVDA')).toBe(false); // nothing of its own is in doubt
    expect(insiderClusterStatus(partial, 'BRK.B')).toBe(true);
    expect(insiderClusterStatus(withCoverage({ ...coverage, unconfirmedSymbols: ['BRK.B'] }), 'BRK-B')).toBeNull();
  });

  it('refuses a missing date and a high unknown filing rate with different explanations', () => {
    for (const [metadata, message] of [
      [{ ...coverage, status: 'blocked', reason: 'index-gap', readIndexDays: 62, missingIndexDates: [day] }, '索引尚有缺日'],
      [{ ...coverage, status: 'blocked', reason: 'filing-limit', unavailableFilings: 12, unattributedFilings: 12 }, '未核實申報過多'],
    ] as const) {
      const file = withCoverage(metadata);
      expect(file).not.toBeNull();
      const context = { market: 'US', insiderBuys: file } as const;
      expect(filterAvailability(candidates, context).insiderCluster).toContain(message);
      expect(applyFilters(candidates, cluster, context)).toEqual([]);
      expect(insiderClusterStatus(file, 'BRK.B')).toBeNull();
    }
  });

  it('rejects contradictory certificates and preserves the legacy incomplete hold', () => {
    expect(withCoverage({ ...coverage, readIndexDays: 62, missingIndexDates: [day] })).toBeNull();
    expect(withCoverage({ ...coverage, unattributedFilings: 6, unavailableFilings: 6 })).toBeNull();
    expect(withCoverage({ ...coverage, unattributedFilings: 5, unavailableFilings: 1 })).toBeNull();
    expect(withCoverage({ ...coverage, unconfirmedSymbols: ['2330.TW'] })).toBeNull();
    expect(insiderClusterStatus(parseInsiderBuys({ ...report, incomplete: true }), 'BRK.B')).toBeNull();
    expect(insiderClusterStatus(parseInsiderBuys(report), 'NVDA')).toBe(false);
  });

  it('keeps a member with an unreadable filing while the rest of a saved list still moves', () => {
    const list = createWatchlist({ name: 'SEC', market: 'US', group: 'us_all', filters: 'ib:1' });
    const partial = withCoverage(coverage);
    const ranked = ['AAPL', 'BRK.B', 'NVDA'].map(symbol => groupItemSchema.parse({
      symbol, name: symbol, status: 'matched', close: 10, changePct: 0, metrics: { rsRank: symbol === 'AAPL' ? 50 : 90 },
    }));
    const members = (previous: string[], filters = 'ib:1') => evaluateWatchlist(
      { ...list, filters, lastViewed: { date: day, members: previous.map(symbol => ({ symbol, name: symbol })) } },
      ranked, null, undefined, undefined, undefined, undefined, partial).map(member => member.symbol);
    expect(members([])).toEqual(['BRK.B']);
    expect(members(['AAPL'])).toEqual(['AAPL', 'BRK.B']); // no exit is invented for the doubtful company
    expect(members(['AAPL', 'NVDA'])).toEqual(['AAPL', 'BRK.B']); // an ordinary exit still happens
    expect(members(['AAPL'], 'ib:1;rs:80')).toEqual(['BRK.B']); // and every other condition still applies
  });
});
