import { expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';

it('accepts filed halves without adding to quarters or changing older documents', () => {
  const legacy = { version: 1, symbol: 'RIO', market: 'US', annual: {end: ['2025-12-31'], fy: [2025], values: {revenue: [110]}} };
  const halfYear = {end: ['2025-06-30'], fy: [2025], half: [1], src: ['sec'], values: {revenue: [50]}};
  const prior = parseFinancials(legacy);
  const next = parseFinancials({...legacy, halfYear, reportingCadence: 'half-year', reportingCadenceByYear: {'2025': 'half-year'}});
  if (prior.status !== 'ok' || next.status !== 'ok') throw new Error('invalid report');
  expect(prior.data.halfYear).toBeUndefined();
  expect(next.data.halfYear).toEqual(halfYear);
  expect(next.data.reportingCadence).toBe('half-year');
  expect(next.data.quarterly).toEqual(prior.data.quarterly);
  const bad = parseFinancials({...legacy, halfYear: {...halfYear, half: [1,2]}});
  expect(bad.status === 'ok' && bad.data.halfYear).toBeUndefined();
});
