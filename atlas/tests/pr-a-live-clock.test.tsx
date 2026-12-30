import { expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { EmptyWatchlist, WatchlistBoard } from '../src/ui/WatchlistBoard';
import { liveQuotes } from '../src/market-data/LiveQuotes';
import { createWatchlist } from '../src/watchlists/model';
import { marketProxyAccess } from '../src/market-data/marketProxyAccess';

it('A1 renders the live receive time inside the existing toolbar, with its stable test id', () => {
  const feed = liveQuotes(), before = feed.lastUpdatedAt;
  feed.lastUpdatedAt = Date.parse('2026-11-04T04:20:00Z');
  try {
    const list = createWatchlist({ name: 'A1', market: 'US', kind: 'manual', group: 'universe-us', filters: '', symbols: ['AAPL'] });
    const html = renderToStaticMarkup(<WatchlistBoard onCreate={() => undefined} list={list} lists={[list]} parameters={[]} parametersReady onSelectList={() => undefined} openChart={() => undefined} navigate={() => undefined} />);
    const toolbar = html.slice(html.indexOf('class="wb-list-toolbar"'), html.indexOf('<ul class="wb-rows"'));
    expect(toolbar).toContain('data-testid="board-live-time"');
    expect(toolbar).toContain('dateTime="2026-11-04T04:20:00.000Z"');
    expect(html.match(/data-testid="board-live-time"/g)).toHaveLength(1);
  } finally { feed.lastUpdatedAt = before; }
});

it('an empty board does not borrow a previously updated batch timestamp', () => {
  const feed = liveQuotes(), before = feed.lastUpdatedAt;
  feed.lastUpdatedAt = Date.parse('2026-12-15T01:53:00Z');
  try {
    const html = renderToStaticMarkup(<WatchlistBoard onCreate={() => undefined} list={undefined} lists={[]} parameters={[]} parametersReady onSelectList={() => undefined} openChart={() => undefined} navigate={() => undefined} />);
    expect(html).not.toContain('data-testid="board-live-time"');
    const empty = renderToStaticMarkup(<EmptyWatchlist onCreate={() => undefined} navigate={() => undefined} />);
    expect(empty).toContain('建立手動清單');
    expect(empty).toContain('到選股建立清單');
    expect(html).not.toContain('已收盤 · 最後成交 —');
  } finally { feed.lastUpdatedAt = before; }
});


it('keeps the same selectable quotation tabs in holdings mode without rendering hidden quotation content', () => {
  const html = renderToStaticMarkup(<WatchlistBoard onCreate={() => undefined} holdingsActive viewSwitch={<button>返回清單</button>} list={undefined} lists={[]} parameters={[]} parametersReady
    onSelectList={() => undefined} openChart={() => undefined} navigate={() => undefined} />);
  expect(html).toContain('返回清單');
  expect(html).toContain('行情來源');
  expect(html).toContain('突破訊號');
  expect(html).toContain('LINE 熱門');
  expect(html).toContain('我的清單');
  expect(html).not.toContain('wb-list-toolbar');
  expect(html).not.toContain('wb-rows');
  expect(html).not.toContain('aria-pressed="true"');
});

it('a populated US board can render without reading a browser market account', () => {
  const access = vi.spyOn(marketProxyAccess, 'getSnapshot').mockReturnValue({ status: 'ready' });
  try {
    const list = createWatchlist({ name: 'US', market: 'US', kind: 'manual', group: 'universe-us', filters: '', symbols: ['ANT'] });
    const html = renderToStaticMarkup(<WatchlistBoard onCreate={() => undefined} list={list} lists={[list]} parameters={[]} parametersReady
      onSelectList={() => undefined} openChart={() => undefined} navigate={() => undefined} />);
    expect(html).toContain('ANT 行情，開啟個股');
    expect(html).not.toContain('board-extended-quote');
    expect(access).not.toHaveBeenCalled();
  } finally { access.mockRestore(); }
});
