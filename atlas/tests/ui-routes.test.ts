import { describe, expect, it } from 'vitest';
import { chartRouteForSymbol, parseRoute, sameRoute, serializeRoute, unwrapLiffState } from '../src/app/routes';

const route = (search: string, fallback: Parameters<typeof parseRoute>[1] = 'markets') => parseRoute(search, fallback).route;

describe('site routes', () => {
  it('lands on the default page with no parameters, without rewriting the URL', () => {
    expect(parseRoute('', 'markets')).toEqual({ route: { page: 'markets', market: 'tw' }, rewrite: false });
    expect(parseRoute('?', 'chart')).toEqual({ route: { page: 'chart' }, rewrite: false });
  });

  it('parses every page and its parameters', () => {
    expect(route('?page=markets&market=us')).toEqual({ page: 'markets', market: 'us' });
    expect(route('?page=markets&market=JP')).toEqual({ page: 'markets', market: 'jp' });
    expect(route('?page=markets&market=cn')).toEqual({ page: 'markets', market: 'tw' });
    expect(route('?page=world')).toEqual({ page: 'world' });
    expect(route('?page=screener&group=tw_g1')).toEqual({ page: 'screener', group: 'tw_g1' });
    expect(route('?page=screener&group=<script>')).toEqual({ page: 'screener' });
    expect(route('?page=chart&symbol=2330.TW&tf=1D')).toEqual({ page: 'chart', symbol: '2330.TW', tf: '1D' });
    expect(route('?page=chart&symbol=nvda&tf=1w')).toEqual({ page: 'chart', symbol: 'NVDA', tf: '1W' });
    expect(route('?page=chart&symbol=^TWII&tf=bogus')).toEqual({ page: 'chart', symbol: '^TWII' });
    expect(route('?page=nope')).toEqual({ page: 'markets', market: 'tw' });
  });

  it('round-trips the screener market and preserves an explicit group and conditions', () => {
    const r = { page: 'screener', market: 'us', group: 'tw_g1', f: 'vol:700000' } as const;
    const url = '?page=screener&market=us&group=tw_g1&f=vol%3A700000';
    expect(parseRoute(url)).toEqual({ route: r, rewrite: false });
    expect(serializeRoute(r)).toBe(url);
    expect(parseRoute('?page=screener&market=us')).toEqual({ route: { page: 'screener', market: 'us' }, rewrite: false });
    expect(route('?page=screener&market= TW ')).toEqual({ page: 'screener', market: 'tw' });
    expect(route('?page=screener&market=jp')).toEqual({ page: 'screener' });
  });

  it('round-trips stock research and drops unsupported or unrelated comparison options', () => {
    const url = '?page=chart&symbol=2330.TW&tf=1W&view=research&benchmark=^TWOII&sessions=252';
    const r = { page: 'chart', symbol: '2330.TW', tf: '1W', view: 'research', benchmark: '^TWOII', sessions: 252 } as const;
    expect(parseRoute(url)).toEqual({ route: r, rewrite: false });
    expect(serializeRoute(r)).toBe(url);
    expect(route('?page=chart&symbol=NVDA&view=research&benchmark=^TWOII&sessions=12')).toEqual({ page: 'chart', symbol: 'NVDA', view: 'research' });
    expect(route('?page=chart&symbol=NVDA&view=other&sessions=252')).toEqual({ page: 'chart', symbol: 'NVDA' });
    expect(route('?page=chart&symbol=NVDA&view=volume&benchmark=^IXIC')).toEqual({ page: 'chart', symbol: 'NVDA', view: 'volume' });
    expect(route('?page=chart&symbol=^TWII&view=research')).toEqual({ page: 'chart', symbol: '^TWII' });
  });

  it('normalizes stock subview names but only accepts decimal digits for research sessions', () => {
    const url = '?page=chart&symbol=NVDA&view=%20ReSeArCh%20&sessions=';
    expect(route(url + '126')).toMatchObject({ view: 'research', sessions: 126 });
    for (const invalid of ['0x15', '2.1e1', '21.0', '%2B21', '%2021', '21x'])
      expect(route(url + invalid)).toEqual({ page: 'chart', symbol: 'NVDA', view: 'research' });
  });

  it('drops comparison only on symbol changes and stock subviews on both kinds of indices', () => {
    const current = { page: 'chart', symbol: 'NVDA', tf: '1W', view: 'research', benchmark: '^IXIC', sessions: 21 } as const;
    expect(chartRouteForSymbol(current, 'NVDA', '1D')).toEqual({ ...current, tf: '1D' });
    expect(chartRouteForSymbol(current, 'AAPL')).toEqual({ page: 'chart', symbol: 'AAPL', tf: '1W', view: 'research' });
    for (const symbol of ['^GSPC', '000001.SS']) {
      expect(chartRouteForSymbol(current, symbol)).toEqual({ page: 'chart', symbol, tf: '1W' });
      expect(route(serializeRoute({ ...current, symbol }))).toEqual({ page: 'chart', symbol, tf: '1W' });
    }
  });

  it('opens a 我的 sub-view from the view parameter and drops unknown ones', () => {
    expect(route('?page=console')).toEqual({ page: 'console' });
    expect(route('?page=console&view=status')).toEqual({ page: 'console', view: 'status' });
    expect(route('?page=console&view=Backup')).toEqual({ page: 'console', view: 'backup' });
    expect(route('?page=console&view=nope')).toEqual({ page: 'console' });
    expect(serializeRoute({ page: 'console', view: 'lists' })).toBe('?page=console&view=lists');
    // The former 自訂分組 sub-view is part of 清單; old links and bookmarks open it.
    expect(route('?page=console&view=groups')).toEqual({ page: 'console', view: 'lists' });
    expect(route('?page=console&view=constructor')).toEqual({ page: 'console' });
    expect(serializeRoute({ page: 'console' })).toBe('?page=console');
    expect(sameRoute({ page: 'console' }, { page: 'console', view: 'app' })).toBe(false);
  });

  it('spells US share classes with a hyphen and leaves other symbols alone', () => {
    expect(route('?page=chart&symbol=BRK.B')).toEqual({ page: 'chart', symbol: 'BRK-B' });
    expect(route('?page=financials&symbol=bf.b')).toEqual({ page: 'financials', symbol: 'BF-B' });
    for (const symbol of ['2330.TW', '6488.TWO', '00679B.TWO', '^GSPC', 'BTC-USD', 'BRK-B'])
      expect(route(`?page=chart&symbol=${symbol}`)).toEqual({ page: 'chart', symbol });
  });

  it('keeps legacy report links (?symbol=&tf=) working as chart links', () => {
    expect(route('?symbol=2330.TW&tf=1D')).toEqual({ page: 'chart', symbol: '2330.TW', tf: '1D' });
    expect(route('?symbol=%5ETWII&timeframe=1W')).toEqual({ page: 'chart', symbol: '^TWII', tf: '1W' });
    expect(route('?symbol=2330')).toEqual({ page: 'chart', symbol: '2330' });
    expect(parseRoute('?symbol=2330.TW&tf=1D').rewrite).toBe(true);
  });

  it('round-trips financial table choices with the period and return timeframe', () => {
    const view = { page: 'financials', symbol: '1101.TW', tf: '1W', p: 'a', view: 'table', statement: 'cashflow' } as const;
    const url = '?page=financials&symbol=1101.TW&tf=1W&p=a&view=table&statement=cashflow';
    expect(serializeRoute(view)).toBe(url);
    expect(parseRoute(url)).toEqual({ route: view, rewrite: false });
    expect(route('?page=financials&symbol=1101.TW&view=chart')).toEqual({ page: 'financials', symbol: '1101.TW', view: 'chart' });
    expect(route('?page=financials&symbol=1101.TW&view=other')).toEqual({ page: 'financials', symbol: '1101.TW' });
    expect(route('?page=financials&symbol=1101.TW&statement=income')).toEqual({ page: 'financials', symbol: '1101.TW' });
    expect(route('?page=financials&symbol=1101.TW&statement=other')).toEqual({ page: 'financials', symbol: '1101.TW' });
  });

  it('unwraps LINE LIFF liff.state (path + query, encoded once or twice)', () => {
    expect(route(`?liff.state=${encodeURIComponent('/atlas/?page=world')}`)).toEqual({ page: 'world' });
    expect(route(`?liff.state=${encodeURIComponent('?symbol=2330.TW&tf=1W')}`)).toEqual({ page: 'chart', symbol: '2330.TW', tf: '1W' });
    expect(route(`?liff.state=${encodeURIComponent(encodeURIComponent('/?page=screener&group=us_g1'))}`)).toEqual({ page: 'screener', group: 'us_g1' });
    expect(route(`?liff.state=${encodeURIComponent('/my-stock-screener/atlas/world')}`)).toEqual({ page: 'world' });
    expect(route(`?liff.state=${encodeURIComponent('/report/index.html#top')}`)).toEqual({ page: 'markets', market: 'tw' });
    expect(route(`?liff.state=${encodeURIComponent('?page=markets&market=kr')}&liff.referrer=x`)).toEqual({ page: 'markets', market: 'kr' });
    // liff.state wins over stray outer parameters and is always rewritten away.
    expect(parseRoute(`?page=world&liff.state=${encodeURIComponent('?page=chart&symbol=NVDA')}`)).toEqual({
      route: { page: 'chart', symbol: 'NVDA' },
      rewrite: true,
    });
    const unwrapped = unwrapLiffState(new URLSearchParams(`liff.state=${encodeURIComponent('/x?page=world#hash')}&utm=1`));
    expect(unwrapped.path).toBe('/x');
    expect(Object.fromEntries(unwrapped.params)).toEqual({ utm: '1', page: 'world' });
  });

  it('serializes canonically and round-trips', () => {
    const routes = [
      { page: 'markets', market: 'eu' },
      { page: 'world' },
      { page: 'screener', group: 'tw_all' },
      { page: 'screener' },
      { page: 'chart', symbol: '^TWII', tf: '1D' },
      { page: 'chart' },
    ] as const;
    for (const r of routes) {
      const search = serializeRoute(r);
      expect(parseRoute(search)).toEqual({ route: r, rewrite: false });
    }
    expect(serializeRoute({ page: 'chart', symbol: '^TWII', tf: '1D' })).toBe('?page=chart&symbol=^TWII&tf=1D');
    expect(sameRoute({ page: 'world' }, { page: 'world' })).toBe(true);
    expect(sameRoute({ page: 'chart', symbol: 'A' }, { page: 'chart', symbol: 'B' })).toBe(false);
  });
});
