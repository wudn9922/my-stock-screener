import { describe, expect, it } from 'vitest';
import { rotationCoverage } from '../src/report/industryRotation';
import { compareByCap, type IndustryStock } from '../src/pages/industryModel';

describe('rotationCoverage', () => {
  it('divides liquid-member counts by the liquid members, and states the filter', () => {
    expect(rotationCoverage({ count: 35, liquidCount: 3, validCount: 3, volumeCount: 3 }))
      .toBe('報酬 3/3 檔 · 量能 3/3 檔（流動性合格 3/35 檔）');
  });
  it('keeps the old wording for files published before the liquidity filter', () => {
    expect(rotationCoverage({ count: 10, validCount: 9, volumeCount: 8 })).toBe('報酬 9/10 檔 · 量能 8/10 檔');
  });
});

describe('compareByCap', () => {
  const stock = (symbol: string, marketCap: number | null, turnover: number | null): IndustryStock =>
    ({ symbol, name: symbol, marketCap, turnover, returns: {} as IndustryStock['returns'] });
  it('never ranks a turnover above a market cap', () => {
    const sorted = [stock('B', null, 3e9), stock('A', 2e9, 1e6), stock('C', 5e9, null), stock('D', null, 4e9), stock('E', null, null)]
      .sort(compareByCap).map((s) => s.symbol);
    expect(sorted).toEqual(['C', 'A', 'D', 'B', 'E']);
  });
  it('breaks ties by symbol', () => {
    expect([stock('Z', 1, null), stock('Y', 1, null)].sort(compareByCap).map((s) => s.symbol)).toEqual(['Y', 'Z']);
  });
});
