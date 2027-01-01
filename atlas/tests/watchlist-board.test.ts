import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { sparkFallbackNote, WatchlistSessionSpark } from '../src/ui/WatchlistSessionSpark';
import { listSnapshot } from '../src/watchlists/listSnapshot';
import { boardIntradayPrint, deviceBoardLists, latestBoardQuote, rowQuote, savedListRows } from '../src/ui/WatchlistBoard';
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

describe('verified quote and device list evidence on the board', () => {
  const time = Date.parse('2026-12-22T17:20:00Z') / 1000;
  const quote = { symbol: 'NVDA', asOf: time, price: 164, change: 1, changePercent: 0.6, regularSessionPrint: { asOf: time, price: 164 } };
  it('shows the actual regular print time in Taipei, not request time or the daily bucket', () => {
    expect(boardIntradayPrint('NVDA', quote, time - 600, true, (time + 90) * 1000)).toMatchObject({ time, label: '盤中 01:20', price: 164 });
    expect(boardIntradayPrint('NVDA', { ...quote, regularSessionPrint: undefined }, time, true, time * 1000)).toBeNull();
    expect(boardIntradayPrint('NVDA', quote, time, false, time * 1000)).toBeNull();
    expect(boardIntradayPrint('NVDA', quote, time, true, Date.parse('2026-12-22T22:00:00Z'))).toBeNull();
  });
  it('counts the same six empty groups and eight favourites as the device backup; does not duplicate rows', () => {
    const groups = Array.from({length: 6}, (_, ix) => ({ kind: 'group' as const, key: 'group:' + ix, name: String(ix), symbols: [] }));
    const symbols = ['2330.TW','2317.TW','2454.TW','NVDA','AAPL','MSFT','TSLA','GOOGL'];
    const favorite = { kind: 'favorites' as const, name: '圖表收藏', key: 'favorites', symbols: [...symbols, '2330.TW'] };
    expect(deviceBoardLists([...groups, favorite, groups[0]!, favorite])).toEqual({
      groups: 6, lists: 7, favorites: 8, populatedGroups: 0, sources: [{ ...favorite, symbols }],
    });
    expect(deviceBoardLists(groups)).toMatchObject({ groups: 6, populatedGroups: 0, sources: [] });
    expect(deviceBoardLists([{ ...groups[0]!, symbols: ['2330.TW'] }])).toMatchObject({ groups: 1, populatedGroups: 1 });
    expect(deviceBoardLists([])).toMatchObject({ groups: 0, favorites: 0, lists: 0, sources: [] });
  });
});

it('explains missing market access only during the regular session', () => {
  expect(sparkFallbackNote('近半年日線', true, true)).toBe('登入後可看盤中走勢；近半年日線');
  expect(sparkFallbackNote('暫無走勢', true, false)).toBe('尚無可驗證的盤中成交；暫無走勢');
  expect(sparkFallbackNote('近半年日線', false, true)).toBe('非正規交易時段，或沒有可驗證的分時成交；近半年日線');
});

it('distinguishes an unfinished price history from a missing trend in its visible and accessible text', () => {
  const render = (loading: boolean) => renderToStaticMarkup(createElement(WatchlistSessionSpark, {
    symbol: 'NVDA', active: false, showHistoryCaption: true, history: null, loading,
  }));
  expect(render(true)).toContain('aria-label="走勢載入中"');
  expect(render(true)).toContain('<small>載入中</small>');
  expect(render(true)).not.toContain('暫無走勢');
  expect(render(false)).toContain('<small>暫無走勢</small>');
  expect(render(false)).not.toContain('載入中');
});
