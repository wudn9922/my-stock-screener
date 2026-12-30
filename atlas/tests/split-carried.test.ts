import { expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { verifiedStockPeEps } from '../src/fundamentals/stockPeEvidence';

// SNDK one month after its 8-for-1 split of 2026-11-20: no report is on the new share count yet.
const ends = ['2026-01-02', '2026-04-03', '2026-07-03', '2026-10-02'];
const file = (eps: number[], split: unknown) => ({
  version: 1, symbol: 'SNDK', market: 'US', currency: 'USD', foreignReporter: false, split,
  annual: { end: ['2026-07-03'], fy: [2026], src: ['sec'], values: { epsDiluted: [9.22] } },
  quarterly: { end: ends, fy: [2026, 2026, 2026, 2027], fq: [2, 3, 4, 1], src: ends.map(() => 'sec'), values: { epsDiluted: eps } },
});
const read = (split: unknown) => {
  const parsed = parseFinancials(file([0.6438, 2.8788, 5.6037, 6.575], split));
  if (parsed.status !== 'ok') throw Error('unreadable fixture');
  return parsed.data;
};
const events = [['2026-11-20', 8]];

it('uses quarters already restated for a split newer than the last report', () => {
  const history = read({ adjusted: true, events, carried: '2026-11-20' });
  expect(history.split.carried).toBe('2026-11-20');
  expect(verifiedStockPeEps(history, '2026-12-22')?.eps).toBeCloseTo(15.7013, 4);
});

it('keeps refusing quarters across a split nobody restated', () => {
  for (const split of [{ adjusted: true, events }, { adjusted: false, events, carried: '2026-11-20' },
    { adjusted: true, events: [...events, ['2026-12-15', 2]], carried: '2026-11-20' }, { adjusted: true, events, carried: 'soon' }])
    expect(verifiedStockPeEps(read(split), '2026-12-22')).toBeNull();
});
