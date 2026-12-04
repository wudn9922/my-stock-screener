import { describe, expect, it } from 'vitest';
import { parseMonthlyRevenue, monthlyYoYs, monthlyRevenueCoverageNotice } from '../src/report/monthlyRevenue';
import { applyFilters, parseFilters, serializeFilters, activeChips, filterAvailability, removeFilter } from '../src/pages/screenerFilters';
import { createWatchlist, evaluateWatchlist } from '../src/watchlists/model';
import { groupItemSchema } from '../src/report/schema';

const row = (month: string, yoy: number | null) => ({ month, revenue: 1000, priorMonthRevenue: 1000, priorYearRevenue: 1000, reported: true, mom: 0, yoy });
const fixture = { version: 1, unit: 'TWD', asOf: '2026-10', generatedAt: '2026-11-29', items: {
  '2330.TW': { rows: [row('2026-08', 10), row('2026-10', 10)], yoy3: 10 },
  '2317.TW': { rows: [row('2026-09', 9), row('2026-10', 10)], yoy3: 9 },
  '1101.TW': { rows: [row('2026-10', null)], yoy3: null },
}};
const items = Object.keys(fixture.items).map(symbol => groupItemSchema.parse({ symbol, close: 100, changePct: 1, maList: [20], maValues: { 20: 95 }, metrics: null }));
describe('monthly revenue', () => {
  it('validates schema, dates and revenue; does not compress missing months', () => {
    const file = parseMonthlyRevenue(fixture)!;
    expect(monthlyYoYs(file, '2330.TW', 3)).toEqual([10, null, 10]);
    expect(parseMonthlyRevenue({ ...fixture, items: { '2330.TW': { rows: [row('2026-10', 10), row('2026-10', 11)], yoy3: null } } })).toBeNull();
    expect(parseMonthlyRevenue({ ...fixture, items: { '2330.TW': { rows: [{ ...row('2026-10', 10), revenue: -1.5 }], yoy3: null } } })).toBeNull();
  });
  it('preserves signed TWD amounts and blank growth from an official negative month', () => {
    const signed = { ...row('2026-10', null), revenue: -689729000,
      priorMonthRevenue: -Number.MAX_SAFE_INTEGER, priorYearRevenue: -125906000, mom: null };
    const file = parseMonthlyRevenue({ ...fixture, items: { '6901.TW': { rows: [signed], yoy3: null } } });
    expect(file?.items['6901.TW']).toEqual({ rows: [signed], yoy3: null });
    expect(monthlyYoYs(file, '6901.TW', 1)).toEqual([null]);
    for (const key of ['revenue', 'priorMonthRevenue', 'priorYearRevenue']) {
      for (const unsafe of [Number.MAX_SAFE_INTEGER + 1, -Number.MAX_SAFE_INTEGER - 1]) {
        expect(parseMonthlyRevenue({ ...fixture, items: { '6901.TW': {
          rows: [{ ...signed, [key]: unsafe }], yoy3: null,
        } } })).toBeNull();
      }
    }
  });
  it('isolates invalid symbols and rows without losing valid siblings', () => {
    const file = parseMonthlyRevenue({ ...fixture, items: {
      ...fixture.items,
      '1101.TW': { rows: [row('2026-11', 10)], yoy3: null },
      'bad-symbol': fixture.items['2330.TW'],
      '9999.TWO': { rows: [{ ...row('2026-10', 10), revenue: -1.5 }], yoy3: null },
      '9998.TWO': { rows: [row('2026-10', 10), row('2026-10', 10)], yoy3: null },
    } });
    expect(Object.keys(file!.items)).toEqual(['2330.TW', '2317.TW']);
    expect(monthlyYoYs(file, '1101.TW', 1)).toEqual([null]);
  });
  it('shows reporting coverage and treats an unreported month as missing', () => {
    const file = parseMonthlyRevenue({ ...fixture, coverage: { month: '2026-10', reported: 30, expected: 100 },
      items: { ...fixture.items, '1101.TW': { rows: [row('2026-09', 9)], yoy3: null } } })!;
    expect(monthlyRevenueCoverageNotice(file)).toBe('10 月營收公布中（30/100 家）');
    expect(monthlyRevenueCoverageNotice({ ...file, coverage: { month: '2026-10', reported: 85, expected: 100 } })).toBeNull();
    expect(monthlyYoYs(file, '1101.TW', 1)).toEqual([null]);
    const context = { market: 'TW' as const, monthlyRevenue: file };
    expect(applyFilters(items, parseFilters('mrev:1:10'), context).map(i => i.symbol)).toEqual(['2330.TW', '2317.TW']);
    expect(applyFilters(items, parseFilters('mrev:1:10;nd:keep'), context).map(i => i.symbol)).toEqual(['2330.TW', '2317.TW', '1101.TW']);
  });
  it('preserves per-company observation dates without promoting comparative values', () => {
    const file = parseMonthlyRevenue({ ...fixture, asOf: '2026-11', items: {
      '2330.TW': { asOf: '2026-11', rows: [{ ...row('2026-11', null), source: 'MOPS', revenue: 0 }], yoy3: null },
      '2317.TW': { asOf: '2026-10', rows: [row('2026-10', 10)], yoy3: null },
      '1101.TW': { asOf: '2026-11', rows: [{ ...row('2026-11', null), reported: false }], yoy3: null },
    } })!;
    expect(file.items['2330.TW']?.asOf).toBe('2026-11');
    expect(file.items['2330.TW']?.rows[0]).toMatchObject({ revenue: 0, source: 'MOPS' });
    expect(file.items['2317.TW']?.asOf).toBe('2026-10');
    expect(monthlyYoYs(file, '2317.TW', 2)).toEqual([null, 10]);
    expect(file.items['1101.TW']).toBeUndefined();
  });
  it('applies both Taiwan monthly gates when a valid file has no comparable values for the entire group', () => {
    const file = parseMonthlyRevenue({ ...fixture, items: Object.fromEntries(
      Object.keys(fixture.items).map(symbol => [symbol, { rows: [row('2026-10', null)], yoy3: null }]),
    ) })!;
    const context = { market: 'TW' as const, monthlyRevenue: file };
    for (const token of ['mrev:3:10', 'mrev3:10']) {
      const availability = filterAvailability(items, context);
      expect(availability[token.startsWith('mrev3:') ? 'mrev3' : 'mrev']).toContain('此群組沒有可用');
      expect(applyFilters(items, parseFilters(token), context)).toEqual([]);
      expect(applyFilters(items, parseFilters(`${token};nd:keep`), context)).toEqual(items);
      // A saved watchlist must not turn whole-group absence into false exits.
      const list = createWatchlist({ name: '月營收保護', market: 'TW', group: 'tw_g1', filters: token });
      const before = JSON.stringify(list);
      expect(() => evaluateWatchlist(list, items, undefined, undefined, undefined, undefined, file))
        .toThrow('保留上次清單');
      expect(JSON.stringify(list)).toBe(before);
      expect(() => evaluateWatchlist({ ...list, filters: `${token};nd:keep` }, items,
        undefined, undefined, undefined, undefined, file)).toThrow('保留上次清單');
    }
    // The unavailable/failed source still blocks watchlist evaluations.
    const list = createWatchlist({ name: '月營收來源故障', market: 'TW', group: 'tw_g1', filters: 'mrev:3:10' });
    for (const source of [undefined, null]) expect(() => evaluateWatchlist(list, items,
      undefined, undefined, undefined, undefined, source)).toThrow('保留上次清單');
    expect(applyFilters(items, parseFilters('mrev:3:10'), { market: 'US', monthlyRevenue: file })).toEqual(items);
  });
  it('round trips, filters at inclusive boundaries and preserves missing policy', () => {
    const filters = parseFilters('mrev:3:10;mrev3:10;nd:keep');
    expect(serializeFilters(filters)).toBe('mrev:3:10;mrev3:10;nd:keep');
    expect(parseFilters('mrev:13:10').mrev).toBeUndefined();
    expect(parseFilters('mrev:0:10').mrev).toBeUndefined();
    expect(activeChips(filters).map(c => c.id)).toEqual(['mrev', 'mrev3']);
    expect(removeFilter(filters, 'mrev').mrev).toBeNull();
    const context = { market: 'TW' as const, monthlyRevenue: parseMonthlyRevenue(fixture) };
    expect(applyFilters(items, parseFilters('mrev:3:10;mrev3:10'), context).map(i => i.symbol)).toEqual(['2330.TW']);
    expect(applyFilters(items, filters, context).map(i => i.symbol)).toEqual(['2330.TW', '1101.TW']);
    expect(applyFilters(items, filters, { ...context, market: 'US' })).toEqual(items);
  });
});
