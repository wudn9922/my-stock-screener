import type { GroupItem, ReportGroup } from '../report/schema';
import type { SavedWatchlist } from './model';

const PREFIX = 'watchlist:';

export const screenerWatchlistKey = (id: string) => PREFIX + id;
export const isScreenerWatchlistKey = (key: string | undefined) => key?.startsWith(PREFIX) ?? false;

export function screenerWatchlist(lists: readonly SavedWatchlist[], requested: string | undefined, hasFilters: boolean) {
  if (requested) return lists.find(list => list.kind === 'manual' && screenerWatchlistKey(list.id) === requested);
  // A legacy URL with filters but no explicit source still means the report's default group.
  return hasFilters ? undefined : lists.find(list => list.kind === 'manual' && list.symbols.length > 0);
}

export function watchlistScreenerGroup(list: SavedWatchlist, universeItems: readonly GroupItem[]): {
  group: ReportGroup;
  missing: string[];
} {
  const bySymbol = new Map(universeItems.filter(item => item.status !== 'failed' && item.close !== null && item.close > 0).map(item => [item.symbol, item]));
  const missing: string[] = [];
  const items: GroupItem[] = [];
  for (const symbol of new Set(list.symbols)) {
    const item = bySymbol.get(symbol);
    if (item) items.push(item);
    else missing.push(symbol);
  }
  return { group: {
    key: screenerWatchlistKey(list.id), name: list.name, market: list.market,
    kind: 'custom', maList: list.maList, items,
  }, missing };
}
