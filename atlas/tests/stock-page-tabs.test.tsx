import { renderToStaticMarkup } from 'react-dom/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { InsiderBuys } from '../src/report/insiderBuys';
import { financialsPart, parseRoute, serializeRoute, type Route } from '../src/app/routes';
import { scrollSection } from '../src/app/routeMemory';
import StockChipsView from '../src/ui/StockChipsView';
import { ANALYSIS_VIEWS, StockSubTabs, StockTabs, stockTabOf } from '../src/ui/StockTabs';

let insiders: InsiderBuys | null | undefined;
vi.mock('../src/ui/useInsiderBuys', () => ({ useInsiderBuys: () => insiders }));
beforeEach(() => { insiders = undefined; });
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
const buys = (over: object = {}) => ({ version: 1, source: 'SEC Form 4', asOf: '2026-11-27', stocks: {
  AAPL: { insiderCount: 2, totalAmount: 1202.07, lastDate: '2026-11-27', clusterBuy: true, insiders: [
    { name: 'Alex Example', title: 'Director', amount: 801.38, lastDate: '2026-11-27' },
    { name: 'Bailey Example', title: 'CFO', amount: 400.69, lastDate: '2026-11-20' }] } }, ...over }) as unknown as InsiderBuys;

describe('stock page grouping', () => {
  it('round-trips the new chart views and the 財務 sub-pages', () => {
    for (const url of ['?page=chart&symbol=2330.TW&view=chips', '?page=chart&symbol=NVDA&view=notices',
      '?page=financials&symbol=2330.TW&part=valuation', '?page=financials&symbol=2330.TW&part=overview&p=a'])
      expect(serializeRoute(parseRoute(url).route)).toBe(url);
    expect(parseRoute('?page=financials&symbol=NVDA&part=other').route).toEqual({ page: 'financials', symbol: 'NVDA' });
    expect(parseRoute('?page=chart&symbol=^TWII&view=chips').route).toEqual({ page: 'chart', symbol: '^TWII' });
  });

  it('opens 總覽 by default and keeps older period, table and statement links on 財報', () => {
    expect(financialsPart({})).toBe('overview');
    expect(financialsPart({ p: 'q' })).toBe('reports');
    expect(financialsPart({ view: 'table' })).toBe('reports');
    expect(financialsPart({ statement: 'cashflow' })).toBe('reports');
    expect(financialsPart({ p: 'q', part: 'valuation' })).toBe('valuation');
  });

  it('starts another view or sub-page at the top, not another period of the same one', () => {
    const chart: Route = { page: 'chart', symbol: 'NVDA' }, reports: Route = { page: 'financials', symbol: 'NVDA', p: 'q' };
    expect(scrollSection({ ...chart, view: 'chips' })).not.toBe(scrollSection(chart));
    expect(scrollSection({ ...chart, tf: '1W' })).toBe(scrollSection(chart));
    expect(scrollSection({ ...reports, part: 'valuation' })).not.toBe(scrollSection(reports));
    expect(scrollSection({ ...reports, p: 'a', view: 'table' })).toBe(scrollSection(reports));
  });

  it('marks 分析 for each of its three views', () => {
    expect(ANALYSIS_VIEWS.map(({ id }) => stockTabOf(id))).toEqual(['analysis', 'analysis', 'analysis']);
    const tabs = renderToStaticMarkup(<StockTabs active={stockTabOf('research')} onSelect={() => undefined} />);
    expect(text(tabs).trim()).toBe('K線 財務 籌碼 分析');
    expect(tabs).toMatch(/aria-current="page"[^>]*stock-tab-analysis/);
    const sub = renderToStaticMarkup(<StockSubTabs label="分析項目" items={ANALYSIS_VIEWS} active="research" onSelect={() => undefined} />);
    expect(text(sub).trim()).toBe('價量 相對大盤 公告');
    expect(sub.match(/aria-current/g)).toHaveLength(1);
  });
});

describe('籌碼 view', () => {
  const view = (symbol: string) => text(renderToStaticMarkup(<StockChipsView symbol={symbol} />));

  it('shows institutions and shareholders for Taiwan stocks, never insider purchases', () => {
    expect(view('9933.TW')).toContain('法人');
    expect(view('9933.TW')).toContain('股東');
    expect(view('9933.TW')).not.toContain('內部人');
    expect(view('0050.TW')).toContain('法人買賣超');
    expect(view('0050.TW')).not.toContain('股東');
  });

  it('lists who bought in a US company with the amounts', () => {
    insiders = buys();
    const shown = view('AAPL');
    for (const part of ['US$1,202', '2 人買進', '近 30 天內部人集體買進', 'Alex Example', 'Director', 'US$801', 'Bailey Example', 'CFO', 'US$401'])
      expect(shown).toContain(part);
    expect(shown).not.toContain('可能有漏');
  });

  it('separates loading, a missing file, no purchase and unread filings', () => {
    expect(view('AAPL')).toContain('載入內部人資料中');
    insiders = null;
    expect(view('AAPL')).toMatch(/資料暫時無法取得。.*重試/);
    expect(view('AAPL')).not.toContain('沒有查到');
    insiders = buys();
    expect(view('NVDA')).toContain('沒有查到內部人用自己的錢買進');
    expect(view('NVDA')).not.toContain('可能有漏');
    insiders = buys({ incomplete: true });
    expect(view('NVDA')).toContain('部分申報還沒讀到，可能有漏。');
  });
});
