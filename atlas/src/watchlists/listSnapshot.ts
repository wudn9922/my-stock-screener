import type { SavedWatchlist } from './model';

/** Read-only projection of the last viewed list, without advancing its comparison baseline. */
export function listSnapshot(list: SavedWatchlist) {
  return list.lastViewed ?? list.history.at(-1);
}
