import { expect, it } from 'vitest';
import { basisNote } from '../src/ui/FinancialBasisNote';

const data = { version: 1, checkedOn: '2026-12-23', symbols: { ACR: { count: 2, latest: '2024-12-31' } } };
it('discloses pending fiscal periods, not a proven error in the current quote P/E', () => {
  expect(basisNote(data, 'ACR')).toBe('EPS 待核對：歷史財報有 2 期尚待確認（最近一期 2024-12-31）。');
  expect(basisNote(data, 'AAPL')).toBeNull();
});
it('does not treat malformed or legacy data as a clean review', () => {
  expect(basisNote({ ...data, symbols: [] }, 'ACR')).toContain('暫無法取得');
  expect(basisNote({ ...data, symbols: { ACR: { count: 2, latest: '2026-02-30' } } }, 'ACR')).toContain('暫無法取得');
});
