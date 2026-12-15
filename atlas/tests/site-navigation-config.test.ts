import { describe, expect, it } from 'vitest';
import { NAV, pageTitleOf } from '../src/app/siteNavigation';
import type { Route } from '../src/app/routes';

describe('site navigation configuration', () => {
  it('keeps the five destinations in the same order and with the same labels', () => {
    expect(NAV.map(({ page, label }) => [page, label])).toEqual([
      ['watchlist', '自選'], ['markets', '市場'], ['screener', '選股'], ['chart', '個股'], ['console', '我的'],
    ]);
  });

  const titles: [Route, string][] = [
    [{ page: 'world' }, '市場 · 全球'], [{ page: 'world', view: 'indices' }, '市場 · 全球'],
    [{ page: 'world', view: 'fx' }, '市場 · 全球'], [{ page: 'world', view: 'commodities' }, '市場 · 全球'],
    [{ page: 'world', view: 'jp-bonds' }, '市場 · 全球'], [{ page: 'chart' }, '圖表'],
    [{ page: 'financials' }, '財報分析'], [{ page: 'mexc' }, 'MEXC 圖表'],
  ];
  it.each(titles)('keeps %o titled %s', (route, title) => expect(pageTitleOf(route)).toBe(title));
});
