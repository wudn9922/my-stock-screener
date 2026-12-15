import { describe, expect, it } from 'vitest';
import { listSnapshot } from '../src/watchlists/listSnapshot';
import { latestBoardQuote, rowQuote, savedListRows } from '../src/ui/WatchlistBoard';
import { createWatchlist, visitWatchlist } from '../src/watchlists/model';

const bar = (time: number, close: number) => ({ time, open: close, high: close, low: close, close, volume: 1 });

describe('watchlist board rows', () => {
  it('shows no rows before a rules list has any recorded result', () => {
    expect(savedListRows(undefined)).toEqual([]);
    expect(savedListRows(createWatchlist({ name: '動能', market: 'TW', group: 'universe-tw', filters: '' }))).toEqual([]);
  });

  it('reads the last viewed result of a rules list without moving its baseline', () => {
    const list = createWatchlist({ name: '動能', market: 'TW', group: 'universe-tw', filters: '' });
    const visited = visitWatchlist(list, [{ symbol: '2330.TW', name: '台積電' }, { symbol: '2317.TW', name: '鴻海' }], '2026-10-27').list;
    const before = structuredClone(visited);
    expect(savedListRows(visited)).toEqual([{ symbol: '2330.TW', name: '台積電' }, { symbol: '2317.TW', name: '鴻海' }]);
    expect(visited).toEqual(before);
  });

  it('chooses lastViewed over a newer unseen history for both rows and events', () => {
    const list = createWatchlist({ name: '動能', market: 'TW', group: 'universe-tw', filters: '' });
    const viewed = visitWatchlist(list, [{ symbol: '2330.TW', name: '台積電' }], '2026-10-27').list;
    const next = visitWatchlist(viewed, [{ symbol: '2317.TW', name: '鴻海' }], '2026-10-28').list;
    const mixed = { ...next, lastViewed: viewed.lastViewed };
    expect(listSnapshot(mixed)?.members).toEqual([{ symbol: '2330.TW', name: '台積電' }]);
    expect(savedListRows(mixed)).toEqual(listSnapshot(mixed)?.members);
    expect(listSnapshot({ ...mixed, lastViewed: null })?.members[0].symbol).toBe('2317.TW');
  });
  it('keeps a manual list in its own order and falls back to the symbol for unknown names', () => {
    const list = createWatchlist({ name: '手動', market: 'US', group: 'universe-us', filters: '', kind: 'manual', symbols: ['NVDA', 'AAPL'] });
    expect(savedListRows(list)).toEqual([{ symbol: 'NVDA', name: 'NVDA' }, { symbol: 'AAPL', name: 'AAPL' }]);
    const visited = visitWatchlist(list, [{ symbol: 'AAPL', name: 'Apple' }], '2026-10-27').list;
    expect(savedListRows(visited)).toEqual([{ symbol: 'NVDA', name: 'NVDA' }, { symbol: 'AAPL', name: 'Apple' }]);
  });
});

describe('watchlist board quote', () => {
  it('computes the daily change against the previous session and a 72×24 path', () => {
    const quote = rowQuote([bar(1, 100), bar(2, 110), bar(3, 99)]);
    expect(quote.close).toBe(99);
    expect(quote.changePct).toBeCloseTo(-10);
    expect(quote.time).toBe(3);
    expect(quote.points.split(' ')).toEqual(['0.0,20.2', '36.0,2.0', '72.0,22.0']);
    expect(quote.trend).toBe(-1);
  });

  it('uses the latest 126 bars (six months) for the path and retains the daily change', () => {
    const bars = Array.from({ length: 200 }, (_, i) => bar(i, 100 + i));
    expect(rowQuote(bars).points.split(' ')).toHaveLength(126);
    expect(rowQuote(bars).trend).toBe(125);
    expect(rowQuote(bars).changePct).toBeCloseTo((299 / 298 - 1) * 100);
  });

  it('has no change or path without two usable closes', () => {
    expect(rowQuote([])).toMatchObject({ close: null, changePct: null, points: '', trend: null });
    expect(rowQuote([bar(1, 5)])).toMatchObject({ close: 5, changePct: null, points: '', trend: null });
    expect(rowQuote([bar(1, 0), bar(2, 5)]).changePct).toBeNull();
  });
});

describe('watchlist board live status input', () => {
  it('has no trade status on an empty or not-yet-loaded list', () => {
    expect(latestBoardQuote([])).toBeUndefined();
    expect(latestBoardQuote([undefined])).toBeUndefined();
  });

  it('uses the newest available trade from the actual rows on the board', () => {
    const quote = (symbol: string, asOf: number) => ({ symbol, asOf, price: 101, change: 1, changePercent: 1 });
    const taiwan = quote('6488.TWO', 100), us = quote('AAPL', 90);
    expect(latestBoardQuote([undefined, taiwan])).toEqual(taiwan);
    expect(latestBoardQuote([us, undefined, taiwan])).toEqual(taiwan);
  });
});
