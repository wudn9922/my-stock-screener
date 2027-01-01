import { expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { ListedFlowLoading, ListedFlowNotice, listedState } from '../src/ui/ForeignFlowRegion';
import { datedFlow, lotAxisFormat } from '../src/ui/ForeignPaneLegend';
import { sparseHoldingScale } from '../src/ui/ForeignOwnershipTrend';

const account = { settled: true, userId: 'fixture', revision: '1', error: null };

it('uses only a settled verified account and the market connection; quotes never decide permission', () => {
  expect(listedState({ ...account, settled: false }, 'signed-out')).toBe('loading');
  expect(listedState(account, 'pending')).toBe('loading');
  expect(listedState({ ...account, revision: 'unverified' }, 'ready')).toBe('loading');
  expect(listedState({ ...account, error: 'offline' }, 'ready')).toBe('unavailable');
  expect(listedState(account, 'quota')).toBe('unavailable');
  expect(listedState({ ...account, userId: null }, 'ready')).toBe('denied');
  expect(listedState(account, 'signed-out')).toBe('denied');
  expect(listedState({ ...account, userId: null, revision: 'guest', error: '登入失效' }, 'signed-out')).toBe('denied');
  expect(listedState(account, 'ready')).toBe('request');
  expect(renderToStaticMarkup(<ListedFlowLoading />)).toBe('<span role="status">上市外資買賣超載入中…</span>');
});

it('keeps the official daily denial notice distinct from an empty position', () => {
  const markup = renderToStaticMarkup(<ListedFlowNotice />);
  expect(markup).toContain('授權待確認');
  expect(markup).toContain('並非零交易');
});

it('renders both signed and zero lots with a date only when a prior observation exists', () => {
  expect(datedFlow({ value: -2738001, date: '2026-12-14' })).toBe('-2,738 張（12/14）');
  expect(datedFlow({ value: 0, date: '2026-12-14' })).toBe('0 張（12/14）');
  expect(datedFlow()).toBeUndefined();
  expect([4000, 80000, -4546.9, -0.2].map(lotAxisFormat.formatter)).toEqual(['4,000', '80,000', '-4,547', '0']);
});

it('pads sparse 6488 absolute shares without introducing a zero anchor or changing the histogram', () => {
  const priceRange = { minValue: 160604.105, maxValue: 161958.404 };
  const range = sparseHoldingScale(() => ({ priceRange }))!.priceRange!;
  expect(range.minValue).toBeGreaterThan(150000);
  expect(range.maxValue - range.minValue).toBeGreaterThan(8000);
  expect(priceRange.minValue).toBe(160604.105);
  expect(sparseHoldingScale(() => null)).toBeNull();
});
