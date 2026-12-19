import { describe, expect, it } from 'vitest';
import { indicatorLiquiditySchema, liquidityDescription } from '../src/report/indicatorLiquidity';

const published = {
  rule: 'prior-completed-sessions-v1', market: 'tw', asOf: '2026-12-15',
  windowSessions: 20, minObservations: 16, minAverageShares: 5000, listed: 1000,
  excludedLow: 12, unknown: 8, qualified: 980, coverageUniverse: 988,
};

describe('full-market indicator liquidity', () => {
  it('labels low volume and unverified volume separately', () => {
    expect(liquidityDescription(indicatorLiquiditySchema.parse(published))).toContain('日均量須達 5,000 股');
    expect(liquidityDescription(indicatorLiquiditySchema.parse(published))).toContain('排除低量 12 檔；量不足以判定 8 檔');
  });
  it('does not display a denominator that silently removes unverified volume', () => {
    expect(indicatorLiquiditySchema.safeParse({ ...published, coverageUniverse: 980 }).success).toBe(false);
  });
});
