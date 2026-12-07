import { describe, expect, it } from 'vitest';
import { normalizeSymbol } from '../src/market-data/MarketDataProvider';
import { alignIndexCurrency } from '../src/market-data/EdgeYahooProvider';
import { isValidChartSymbol, validateQuotesRequest } from '../../supabase/functions/market-chart/validate';
import { appSchema, emptySymbol, symbolStateSchema } from '../src/storage/schema';
import { parseLaunchParams } from '../src/app/LaunchParams';
import { isCanonicalSymbol, isIndexSymbol } from '../src/market-data/MarketProfile';

describe('Shanghai/Shenzhen index symbols (world-index page)', () => {
  it.each(['000001.SS', '000300.SS', '399001.SZ', '399006.SZ'])('accepts %s as an index', (symbol) => {
    expect(normalizeSymbol(symbol.toLowerCase())).toBe(symbol);
    expect(isIndexSymbol(symbol)).toBe(true);
    expect(isValidChartSymbol(symbol)).toBe(true);
    expect(parseLaunchParams('?symbol=' + symbol)?.symbol).toBe(symbol);
  });

  it.each(['00001.SS', '0000001.SS', '000001.SH', '2330.SS'])('rejects %s', (symbol) => {
    expect(() => normalizeSymbol(symbol)).toThrow();
  });

  it.each(['600519.SS', '000001.SZ', '399006.SS', '000300.SZ'])('does not route or quote mainland non-index %s', symbol => {
    expect(isIndexSymbol(symbol)).toBe(false);
    expect(isCanonicalSymbol(symbol)).toBe(false);
    expect(isValidChartSymbol(symbol)).toBe(false);
    expect(validateQuotesRequest(symbol).ok).toBe(false);
    expect(parseLaunchParams('?symbol=' + symbol)?.error).toContain('不支援陸股個股');
  });

  it('reads old favorites and drawings without enabling a quote or removing another market', () => {
    const old = { watchlist: ['BABA', '600519.SS', '000001.SS'], activeSymbol: '600519.SS', provider: 'market' };
    expect(appSchema.parse(old)).toMatchObject(old);
    expect(symbolStateSchema.parse(emptySymbol('600519.SS')).symbol).toBe('600519.SS');
    for (const supported of ['BABA', 'PDD', 'TSM', '2330.TW', '^HSI', '^N225']) {
      expect(isCanonicalSymbol(supported)).toBe(true);
      expect(isValidChartSymbol(supported)).toBe(true);
    }
  });

  it('labels CNY index points with the profile currency instead of rejecting them', () => {
    const raw = { chart: { result: [{ meta: { currency: 'CNY' } }] } };
    const aligned = alignIndexCurrency(raw, '000001.SS') as typeof raw;
    expect(aligned.chart.result[0]!.meta.currency).toBe('USD');
    expect(raw.chart.result[0]!.meta.currency).toBe('CNY');
  });

  it('keeps Taiwan stock symbols out of the index rule', () => {
    expect(isIndexSymbol('2330.TW')).toBe(false);
  });
});
