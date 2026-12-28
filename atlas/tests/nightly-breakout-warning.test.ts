import { expect, it } from 'vitest';
import { parseNightlyMarketSlices } from '../src/report/nightlyMarketSlices';
import { applyNightlyBreakoutWarning, parseBreakoutWarning } from '../src/report/breakoutWarning';

const params = { windowDays: 21, observationDays: 5, minSignals: 15, rule: 'hold5', percentileWindow: 504, percentileMinValid: 252,
  lowPercentile: 10, horizonDays: 40, drawdown: 0.07, episodeGapDays: 20, jumpLimit: 0.3 };
const rows = [
  { date: '2026-11-17', rate: 0.52, n: 600, pct: 30.2, low: false },
  { date: '2026-11-18', rate: 0.40, n: 650, pct: 4.1, low: true },
  { date: '2026-11-19', rate: 0.385, n: 678, pct: 0.6, low: true },
];
const stats = { episodes: 11, hits: 5, avgDrawdown: -0.084, baseHitRate: 0.2445, baseAvgDrawdown: -0.052, pending: 1,
  list: [{ date: '2022-05-13', rate: 0.5723, pct: 8.6, drawdown: -0.1188, hit: true }, { date: '2026-11-03', rate: 0.41, pct: 3, drawdown: null, hit: null }] };
const tw = { asOf: '2026-11-19', index: { symbol: '^TWII', name: '加權指數' }, stocks: 1988, failedStocks: 0, note: '台股只採用突破20EMA。',
  methods: { ema20: { label: '突破20EMA', rows, latest: { ...rows[2]!, lowDays: 2 }, stats } },
  closes: rows.map((r, i) => ({ date: r.date, close: 38000 + i * 100 })) };
const payload = { version: 1, generatedAt: '2026-11-20T00:00:00Z', params, markets: { tw } };

it('upgrades only Taiwan from the verified nightly breakout slice, not different rules or an older run', () => {
  const prior = parseBreakoutWarning({ ...payload, markets: { tw, us: tw } });
  const asOf = '2026-11-20';
  const slice = { version: 1 as const, asOf, breadth: null, breakoutWarning: {
    ...payload, markets: { tw: { ...tw, asOf } },
  }, rs: { benchmark: '^TWII' as const, ranks: {} } };
  const merged = applyNightlyBreakoutWarning(prior, slice);
  expect(merged.data?.markets.tw?.asOf).toBe(asOf);
  expect(merged.data?.markets.us?.asOf).toBe(tw.asOf);
  expect(applyNightlyBreakoutWarning(merged, slice)).toBe(merged);
  expect(applyNightlyBreakoutWarning(prior, { ...slice, breakoutWarning: {
    ...slice.breakoutWarning, params: { ...params, horizonDays: 20 },
  } })).toBe(prior);
});

it('keeps the canonical dated warning while using nightly RS without a verified warning', () => {
  const prior = parseBreakoutWarning(payload);
  const overlay = parseNightlyMarketSlices({ version: 1, asOf: '2026-11-20', breadth: {}, breakoutWarning: null,
    rs: { benchmark: '^TWII', ranks: { '2330.TW': 83 } } });
  expect(overlay?.rs.ranks['2330.TW']).toBe(83);
  expect(applyNightlyBreakoutWarning(prior, overlay)).toBe(prior);
  expect(prior.data?.markets.tw?.asOf).toBe('2026-11-19');
});
