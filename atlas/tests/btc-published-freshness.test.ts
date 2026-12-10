import { describe, expect, it } from 'vitest';
import { worldAssetFreshness } from '../src/market-data/WorldAssetProvider';
import { worldAssetsSchema } from '../src/report/research';
import fixture from './fixtures/research-public/world-assets.json';

const btc = { ...worldAssetsSchema.parse(fixture).series.btcusdt!, asOf: '2026-12-04' };
describe('published BTC freshness counts completed UTC sessions, including weekends', () => {
  it.each([
    ['2026-12-06T07:59:59+08:00', ''],
    ['2026-12-06T08:00:00+08:00', '已落後 1 根 UTC 日 K，非即時報價'],
    ['2026-12-07T00:00:00Z', '已落後 2 根 UTC 日 K，非即時報價'],
  ])('%s', (clock, label) => {
    expect(worldAssetFreshness({ ...btc, fetchedAt: clock }, Date.parse(clock))).toBe(label);
  });
  it('does not clear the vendor stale flag on the latest completed day or apply crypto sessions to FX', () => {
    expect(worldAssetFreshness({ ...btc, status: 'stale' }, Date.parse('2026-12-05T12:00Z'))).toBe('沿用有效報價');
    expect(worldAssetFreshness({ ...btc, symbol: 'FX-USDJPY' }, Date.parse('2026-12-07T00:00Z'))).toBe('');
  });
});
