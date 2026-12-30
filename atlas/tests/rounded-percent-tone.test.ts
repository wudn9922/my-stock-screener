import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { groupItemSchema } from '../src/report/schema';
import { Row, rowMaDistance } from '../src/pages/ScreenerResultRow';
import { EMPTY_FILTERS } from '../src/pages/screenerFilters';
import { filterAndSortItems, metricPill } from '../src/pages/screenerItems';
import { MetricCell, metric } from '../src/ui/MarketColumns';
import { formatPercent, toneClass } from '../src/ui/format';

describe('percent label and its directional color use the same precision', () => {
  it.each([
    { value: -0.049, text: '0.0%', tone: 'flat' },
    { value: 0.049, text: '0.0%', tone: 'flat' },
    { value: -0.05, text: '-0.1%', tone: 'down' },
    { value: 0.05, text: '+0.1%', tone: 'up' },
    { value: -0, text: '0.0%', tone: 'flat' },
    { value: null, text: '—', tone: 'flat' },
    { value: Number.NaN, text: '—', tone: 'flat' },
  ])('displays $value as $text with $tone tone', ({ value, text, tone }) => {
    expect(formatPercent(value, 1)).toBe(text);
    expect(toneClass(value, 1)).toBe(tone);
  });

  it('keeps visible two-decimal changes and raw price tones directional', () => {
    expect(formatPercent(-0.049, 2)).toBe('-0.05%');
    expect(toneClass(-0.049, 2)).toBe('down');
    expect(toneClass(0.001)).toBe('up');
  });
});

const row = (distance: number) => groupItemSchema.parse({
  symbol: '2330.TW', name: '台積電', close: 100, maList: [20], maValues: { 20: 100 },
  changePct: 0.04, metrics: { ma: { 20: distance, 50: distance }, ema20: distance, r21: distance },
});

it.each([
  [-0.049, 'flat', '0.0%'], [0.049, 'flat', '0.0%'],
  [-0.05, 'down', '-0.1%'], [0.05, 'up', '+0.1%'],
] as const)('keeps real screener distance %s aligned with %s without changing raw data', (distance, tone, text) => {
  const item = row(distance);
  const html = renderToStaticMarkup(createElement(Row, {
    item, pe: undefined, pills: [], growth: null, growthSourceFailed: false, filters: EMPTY_FILTERS,
    top: 0, onOpen: () => {}, compact: true, simple: false, cards: false, displayMode: 'default',
  }));
  expect(html).toContain(`class="row-ma-bar ${tone}"`);
  expect(html).toContain(`class="ma-pill ${tone}"`);
  expect(html).toContain(`MA20 ${text}`);
  expect(html).toContain('class="row-quote up"'); // the separate +0.04% quote still uses two decimal places.
  for (const key of ['ema20', 'ma50', 'r21'] as const)
    expect(metricPill(item, key)).toMatchObject({ text: expect.stringContaining(text), tone });
  // The shared watchlist/desktop table MA column already has no directional class.
  expect(renderToStaticMarkup(createElement(MetricCell, { item, column: 'ma' })))
    .toBe(`<span class="market-number">${text}</span>`);
  expect(rowMaDistance(item, 20)).toBe(distance);
  expect(metric(item, 'ma')).toBe(distance);
});

it('never rounds distances before sorting', () => {
  expect(filterAndSortItems([row(-0.049), row(0.049)], '', 'ma').map(item => item.metrics?.ema20))
    .toEqual([0.049, -0.049]);
});
