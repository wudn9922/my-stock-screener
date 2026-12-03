import { describe, expect, it } from 'vitest';
import { groupItemSchema } from '../src/report/schema';
import { createWatchlist } from '../src/watchlists/model';
import { isScreenerWatchlistKey, screenerWatchlist, screenerWatchlistKey, watchlistScreenerGroup } from '../src/watchlists/screenerSource';

function list(kind: 'rules' | 'manual', symbols: string[], name = '自選') {
  return createWatchlist({ name, market: 'TW', group: 'universe-tw', filters: '', kind, symbols });
}

describe('Screener shared watchlist source', () => {
  it('defaults to a nonempty manual list without taking over existing report and filter URLs', () => {
    const empty = list('manual', [], '空清單');
    const manual = list('manual', ['2330.TW']);
    const rule = list('rules', ['2317.TW'], '條件');
    const lists = [empty, rule, manual];
    expect(screenerWatchlist(lists, undefined, false)).toBe(manual);
    expect(screenerWatchlist(lists, undefined, true)).toBeUndefined();
    expect(screenerWatchlist(lists, 'tw_g1', false)).toBeUndefined();
    expect(screenerWatchlist(lists, screenerWatchlistKey(rule.id), false)).toBeUndefined();
    expect(screenerWatchlist(lists, screenerWatchlistKey(empty.id), false)).toBe(empty);
    const deleted = screenerWatchlistKey('absent');
    expect(isScreenerWatchlistKey(deleted)).toBe(true);
    expect(screenerWatchlist(lists, deleted, false)).toBeUndefined();
  });

  it('uses exact stored membership and order, with no duplicate or substitute rows', () => {
    const source = list('manual', ['2330.TW', '2317.TW', '2330.TW', '0050.TW', '9999.TW']);
    const group = watchlistScreenerGroup(source, [
      groupItemSchema.parse({ symbol: '2303.TW', close: 40 }),
      groupItemSchema.parse({ symbol: '2317.TW', close: 63 }),
      groupItemSchema.parse({ symbol: '2330.TW', close: 584 }),
      groupItemSchema.parse({ symbol: '0050.TW', close: null }),
    ]);
    expect(group.group.items.map(item => item.symbol)).toEqual(['2330.TW', '2317.TW']);
    expect(group.missing).toEqual(['0050.TW', '9999.TW']);
    expect(source.symbols).toEqual(['2330.TW', '2317.TW', '2330.TW', '0050.TW', '9999.TW']);
  });
});
