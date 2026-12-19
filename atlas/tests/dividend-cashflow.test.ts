import { describe, expect, it, vi } from 'vitest';
import { displayCashPerShare, dividendCashflow, supplementaryPremium, taipeiDay } from '../src/holdings/dividendCashflow';
import type { Holding } from '../src/holdings/model';
import { cashDividendsSchema, fetchCashDividends } from '../src/holdings/twCashDividends';

const holding: Holding = { id: 'a', accountId: 'b', symbol: '2330.TW', market: 'TW', costCurrency: 'TWD', quantity: '1000', averageCost: '100', source: 'manual', updatedAt: '2026-01-01T00:00:00Z' };
const event = (exDate: string, perShare: number, paymentDate: string | null = null) => ({ exDate, perShare, paymentDate, year: exDate });
const today = '2026-11-28';

describe('Taiwan dividend cashflow', () => {
  it('uses shares, includes day 0 and 90, excludes day 91, and retains unknown payment date', () => {
    const result = dividendCashflow([holding, { ...holding, market: 'US', symbol: 'AAPL', costCurrency: 'USD' }], {
      '2330.TW': { checked: today, events: [event(today, 20), event('2027-02-26', 2, '2027-03-01'), event('2027-02-27', 5)] },
    }, today);
    expect(result.upcoming.map(row => [row.exDate, row.shares, row.amount, row.paymentDate])).toEqual([
      [today, '1000', '20000', null], ['2027-02-26', '1000', '2000', '2027-03-01'],
    ]);
    expect(result.total).toBe('22000');
    expect(result.upcoming[0]?.premium).toBe('422');
  });

  it('applies exact threshold and cap', () => {
    expect(supplementaryPremium('19999.99')).toBe('0');
    expect(supplementaryPremium('20000')).toBe('422');
    expect(supplementaryPremium('10000000')).toBe('211000');
    expect(supplementaryPremium('10000001')).toBe('211000');
  });

  it('uses trailing calendar year and weighted average cost across accounts; unknown stays null', () => {
    const data = { '2330.TW': { checked: today, events: [event('2025-11-27', 99), event('2025-11-28', 2), event('2026-05-01', 3), event(today, 20)] } };
    const result = dividendCashflow([holding, { ...holding, accountId: 'c', averageCost: '300' }], data, today);
    expect(result.yields[0]?.yieldPct).toBe('2.5');
    expect(dividendCashflow([holding], {}, today).yields[0]?.yieldPct).toBeNull();
    expect(dividendCashflow([holding], { '2330.TW': { checked: '2026-01-01', events: data['2330.TW'].events } }, today).yields[0]?.yieldPct).toBeNull();
    expect(dividendCashflow([{ ...holding, averageCost: '0' }], data, today).yields[0]?.yieldPct).toBeNull();
  });

  it('restates only historical yield to the current share basis, preserving precise payout', () => {
    const upcoming = event(today, 6.000036);
    const past = { ...event('2026-07-16', 25.5), perCurrentShare: 2.55 };
    const stock = { checked: today, events: [past, upcoming] };
    const data = { '2330.TW': stock };
    const result = dividendCashflow([holding], data, today);
    expect(result.yields[0]?.yieldPct).toBe('2.55');
    expect(result.total).toBe('6000.036');
    expect(displayCashPerShare(upcoming.perShare)).toBe('6');
    const unverified = { '2330.TW': { ...stock, events: [{ ...past, perCurrentShare: null }, upcoming] } };
    expect(dividendCashflow([holding], unverified, today).yields[0]).toMatchObject({ yieldPct: null, basisUnknown: true });
  });

  it('validates structured source and Taipei date', () => {
    const source = { version: 1, generatedAt: '2026-11-28T00:00:00Z', stocks: {
      '2330.TW': { checked: today, events: [event(today, 20)] },
      '6488.TWO': { checked: today, events: [event(today, 20, '2026-11-27')] },
      '1234.TW': { checked: 'bad-date', events: [] },
      AAPL: { checked: today, events: [event(today, 20)] },
    } };
    expect(Object.keys(cashDividendsSchema.parse(source).stocks)).toEqual(['2330.TW']);
    expect(cashDividendsSchema.safeParse({ ...source, version: 2 }).success).toBe(false);
    expect(cashDividendsSchema.safeParse({ ...source, stocks: null }).success).toBe(false);
    expect(taipeiDay(Date.parse('2026-11-27T16:00:00Z'))).toBe(today);
  });
  it('preserves published bounds, treating missing or invalid bounds as unknown without dropping stocks', () => {
    const stocks = { '2330.TW': { checked: today, events: [] } };
    const doc = { version: 1, generatedAt: '2026-11-28T00:00:00Z', stocks };
    const window = { start: '2025-11-20', end: '2027-03-10' };
    expect(cashDividendsSchema.parse({ ...doc, window }).window).toEqual(window);
    expect(cashDividendsSchema.parse(doc).window).toBeUndefined();
    for (const invalid of [
      { start: '2027-03-10', end: '2025-11-20' },
      { start: '2026-02-30', end: '2027-03-10' },
      { start: '2025-11-20' },
    ]) {
      const parsed = cashDividendsSchema.parse({ ...doc, window: invalid });
      expect(parsed.window).toBeUndefined();
      expect(parsed.stocks).toEqual(stocks);
    }
  });

  it('uses the independent snapshot URL and rejects stale envelopes', async () => {
    const now = Date.now();
    const doc = { version: 1, generatedAt: new Date(now).toISOString(), stocks: {} };
    const fetcher = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => doc })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ ...doc, generatedAt: new Date(now - 5 * 86400000).toISOString() }) });
    vi.stubGlobal('fetch', fetcher);
    try {
      await expect(fetchCashDividends()).resolves.toEqual(doc);
      expect(String(fetcher.mock.calls[0]?.[0])).toMatch(/\/tw-cash-dividends\.json$/);
      await expect(fetchCashDividends()).rejects.toThrow('Cash dividends unavailable');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
