import { expect, it } from 'vitest';
import { idleSearchGroups } from '../src/ui/searchRanking';
it('keeps five watchlist suggestions after recents, even with overlapping lists', () => {
  const recent = [{ symbol: '2330.TW', name: '台積電' }];
  const lists = [['2330.TW', 'AAPL', 'NVDA'], ['NVDA', 'MSFT', 'TSM', 'COST', 'AMZN']];
  const groups = idleSearchGroups(recent, lists, [{ symbol: 'AAPL', name: 'Apple' }]);
  expect(groups.recent).toEqual(recent);
  expect(groups.favorites.map(row => row.symbol)).toEqual(['AAPL', 'NVDA', 'MSFT', 'TSM', 'COST']);
  expect(groups.favorites[0]!.name).toBe('Apple');
});
it('does not hide a watchlist stock merely because it was sixth in history', () => {
  const recent = ['A', 'B', 'C', 'D', 'E', 'F'].map(symbol => ({ symbol, name: symbol }));
  expect(idleSearchGroups(recent, [['A', 'F']], []).favorites.map(row => row.symbol)).toEqual(['F']);
});
