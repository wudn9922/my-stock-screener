import { describe, expect, it } from 'vitest';
import { normalizedRecent } from '../src/app/recentSearch';

describe('canonical search history', () => {
  const directory = [{ symbol: '2330.TW', name: '台積電' }, { symbol: '6221.TWO', name: '晉泰' }];
  it.each(directory)('combines bare and qualified visits to $symbol and restores the catalog name', row => {
    const code = row.symbol.split('.')[0]!;
    for (const pair of [[code, row.symbol], [row.symbol, code]]) {
      expect(normalizedRecent(pair.map(symbol => ({ symbol, name: code })), directory)).toEqual([row]);
    }
  });
  it('retains order, does not guess an exchange, and migrates idempotently', () => {
    const input = [{ symbol: '9999', name: '' }, { symbol: '6221', name: '' }, { symbol: '2330', name: '' }];
    const first = normalizedRecent(input, [...directory, { symbol: '9999.TW', name: '上市' }, { symbol: '9999.TWO', name: '上櫃' }]);
    expect(first).toEqual([{ symbol: '9999', name: '9999' }, directory[1], directory[0]]);
    expect(normalizedRecent(first, directory)).toEqual(first);
  });
});
