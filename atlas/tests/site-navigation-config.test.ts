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
    [{ page: 'world' }, '美債與利率'], [{ page: 'world', view: 'indices' }, '世界指數'],
    [{ page: 'world', view: 'fx' }, '匯率'], [{ page: 'world', view: 'commodities' }, '原物料'],
    [{ page: 'world', view: 'jp-bonds' }, '日本國債利差'], [{ page: 'chart' }, '圖表'],
    [{ page: 'financials' }, '財報分析'], [{ page: 'mexc' }, 'MEXC 圖表'],
  ];
  it.each(titles)('keeps %o titled %s', (route, title) => expect(pageTitleOf(route)).toBe(title));
});
