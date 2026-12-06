import { ChartCandlestick, LayoutDashboard, ListFilter, Star, UserRound } from 'lucide-react';
import { SCREENER_HOSTING } from './HostingMode';
import type { NavPage } from './routeMemory';
import type { Page, Route } from './routes';

/** The report pages exist only where the daily report is published (the screener site). */
export const DEFAULT_PAGE: Page =
  import.meta.env?.VITE_DEFAULT_PAGE === 'chart' || (!SCREENER_HOSTING && import.meta.env?.VITE_DEFAULT_PAGE !== 'markets')
    ? 'chart'
    : import.meta.env?.VITE_DEFAULT_PAGE === 'markets' ? 'markets' : 'watchlist';

export const NAV: { page: NavPage; label: string; icon: typeof Star }[] = [
  { page: 'watchlist', label: '自選', icon: Star },
  { page: 'markets', label: '市場', icon: LayoutDashboard },
  { page: 'screener', label: '選股', icon: ListFilter },
  { page: 'chart', label: '個股', icon: ChartCandlestick },
  { page: 'console', label: '我的', icon: UserRound },
];
const PAGE_TITLES: Record<Page, string> = {
  markets: '市場',
  world: '世界指數',
  themes: '題材輪動',
  warrants: '權證查詢',
  screener: '選股',
  chart: '圖表',
  financials: '財報分析',
  mexc: 'MEXC 圖表',
  watchlist: '自選',
  console: '我的',
};
const RATES_TITLE = '美債與利率';

export const pageTitleOf = (route: Route) => route.page === 'world'
  ? route.view === 'jp-bonds' ? '日本國債利差' : route.view === 'commodities' ? '原物料' : route.view === 'fx' ? '匯率' : route.view === 'indices' ? PAGE_TITLES.world : RATES_TITLE
  : PAGE_TITLES[route.page];
