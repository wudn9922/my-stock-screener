import { expect, it } from 'vitest';
import { researchBenchmarks, researchComparison } from '../src/app/stockResearchRoute';

it('defaults OTC to TPEx while preserving an explicitly selected TAIEX benchmark', () => {
  expect(researchBenchmarks('6488.TWO')[0][0]).toBe('^TWOII');
  expect(researchComparison('6488.TWO', '^TWOII', 63)).toEqual({});
  expect(researchComparison('6488.TWO', '^TWII', 21)).toEqual({ benchmark: '^TWII', sessions: 21 });
  expect(researchComparison('6488.TWO', 'UNVALIDATED', 21)).toEqual({ sessions: 21 });
  expect(researchBenchmarks('2330.TW')[0][0]).toBe('^TWII');
  expect(researchBenchmarks('AAPL')[0][0]).toBe('SPY');
});
