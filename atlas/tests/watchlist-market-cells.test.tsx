import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import type { GroupItem } from '../src/report/schema';
import { MetricCell, metric, orderRows } from '../src/ui/MarketColumns';

const item = (volume: number) => ({ volume }) as GroupItem;
const volumeCell = (volume: number, shares: boolean) =>
  renderToStaticMarkup(<MetricCell item={item(volume)} column="volume" shares={shares} />);

it('groups US shares for display only, preserves their exact tooltip, and leaves Taiwan lots unchanged', () => {
  expect(volumeCell(285_019_409, true)).toContain('title="285,019,409 股">2.85億</span>');
  expect(volumeCell(17_490_107, true)).toContain('title="17,490,107 股">1,749萬</span>');
  expect(volumeCell(0, true)).toContain('title="0 股">0</span>');
  expect(volumeCell(16_697_999, false)).toBe('<span class="market-number">16,697</span>');
  const rows = [{ symbol: 'A', data: item(17_490_108) }, { symbol: 'B', data: item(17_490_102) }];
  expect(orderRows(rows, { key: 'volume', asc: true }, (row, key) => metric(row.data, key))
    .map(row => row.symbol)).toEqual(['B', 'A']);
});
