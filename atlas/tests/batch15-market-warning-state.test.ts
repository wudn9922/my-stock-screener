import { expect, it } from 'vitest';
import { currentMarketDrawdown } from '../src/report/marketWarnings';

it('reports a 60-observation drawdown only for a verified contemporary benchmark snapshot', () => {
  const days = Array.from({ length: 60 }, (_, i) => ({
    date: new Date(Date.UTC(2026, 9, i + 1)).toISOString().slice(0, 10),
    close: i === 59 ? 74.3 : 100,
  }));
  expect(currentMarketDrawdown(days, days[59]!.date)).toBeCloseTo(0.257, 10);
  expect(currentMarketDrawdown(days.slice(1), days[59]!.date)).toBeNull();
  expect(currentMarketDrawdown(days, '2026-12-01')).toBeNull();
  expect(currentMarketDrawdown([...days.slice(0, -1), { ...days[59]!, close: null }], days[59]!.date)).toBeNull();
});
