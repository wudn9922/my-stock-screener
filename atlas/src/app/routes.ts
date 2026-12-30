import { isIndexSymbol } from '../market-data/MarketProfile';
import { researchComparison, type ResearchComparison } from './stockResearchRoute';
import { MARKET_KEYS, type MarketKey } from '../report/schema';
import { validMexcPair, type MexcMarket } from '../holdings/mexcPair';
import { parseLaunchTimeframe } from './LaunchParams';
import type { Timeframe } from '../market-data/MarketDataProvider';

/**
 * Site routes live in the query string so the static GitHub Pages deployment needs no rewrites:
 * `?page=markets&market=tw`, `?page=world` (US Treasuries and rates, the default; aliases `?page=rates`, `?page=bonds`,
 * old `&view=rates`), `?page=world&view=indices` (world indices),
 * `?page=themes&theme=ai-chips` (`&market=tw` for the Taiwan themes; the US ones are the default; `&v=map` for the heatmap view), `?page=screener&market=us` or `?page=screener&group=tw_g1`, `?page=chart&symbol=2330.TW&tf=1D`, `?page=console&view=status` (a 我的 sub-view),
 * `?page=rankings` (Taiwan foreign holdings; `&market=us` for US insider purchases),
 * `?page=financials&symbol=AAPL&p=q` (not in the bottom bar; opened from the chart header). Legacy report links (`?symbol=…&tf=…`) open the chart.
 * LINE LIFF wraps the original path and query in `liff.state`, which is unwrapped first.
 */
export const PAGES = ['markets', 'world', 'themes', 'screener', 'chart', 'financials', 'watchlist', 'console', 'rankings', 'warrants', 'mexc'] as const;
export type Page = (typeof PAGES)[number];

/** 我的 sub-views (`?page=console&view=status`); desktop presents the corresponding settings as tabs. */
export const CONSOLE_VIEWS = ['parameters', 'lists', 'notifications', 'app', 'status', 'backup', 'admin'] as const;
/** Old 我的 links: 自訂分組 is now part of 清單. */
const CONSOLE_VIEW_ALIASES: Record<string, ConsoleView> = { groups: 'lists' };
export type ConsoleView = (typeof CONSOLE_VIEWS)[number];
export type FinancialsDisplayMode = 'chart' | 'table';
export type FinancialStatement = 'income' | 'balance' | 'cashflow';
/** 財務 sub-pages: 總覽, 財報, 估值. */
export type FinancialsPart = 'overview' | 'reports' | 'valuation';
/** Links without `part` open 總覽, except older links that already picked a period, table or statement. */
export const financialsPart = (route: { part?: FinancialsPart; p?: unknown; view?: unknown; statement?: unknown }): FinancialsPart =>
  route.part ?? (route.p || route.view || route.statement ? 'reports' : 'overview');

export type Route =
  | { page: 'markets'; market: MarketKey }
  /** The US rates view is the default; other global views carry an explicit `view`. */
  | { page: 'world'; view?: 'indices' | 'commodities' | 'fx' | 'jp-bonds' }
  /** `market` is only present for Taiwan (`'tw'`); omitted means the US themes. `v: 'map'` shows the heatmap; omitted means the list. */
  | { page: 'themes'; theme?: string; market?: 'tw'; v?: 'map' }
  /** Taiwan foreign holdings; `'us'` shows US insider purchases. */
  | { page: 'rankings'; market?: 'us' }
  /** `view: 'near'` is the 快突破 list; it keeps only the market. */
  | { page: 'screener'; market?: 'tw' | 'us'; group?: string; f?: string; view?: 'near' }
  | { page: 'console'; view?: ConsoleView }
  | { page: 'watchlist'; list?: string }
  | { page: 'mexc'; market?: MexcMarket; pair?: string }
  | { page: 'warrants'; symbol?: string }
  | ({ page: 'chart'; symbol?: string; tf?: Timeframe; view?: 'chips' | 'volume' | 'research' | 'notices' } & ResearchComparison)
  /** q/a stores the period choice; US defaults to quarters, Taiwan to annual. tf returns to the chart. */
  | { page: 'financials'; symbol?: string; p?: 'q' | 'a'; tf?: Timeframe; view?: FinancialsDisplayMode; statement?: FinancialStatement; part?: FinancialsPart };

export const DEFAULT_MARKET: MarketKey = 'tw';
const GROUP_KEY = /^[A-Za-z0-9_.:-]{1,80}$/;
const THEME_KEY = /^[a-z0-9-]{1,40}$/;
/** Changing charts keeps the stock subview, not another symbol's comparison. Indices have no stock subviews. */
export function chartRouteForSymbol(route: Extract<Route, { page: 'chart' }>, symbol: string, tf = route.tf): Extract<Route, { page: 'chart' }> {
  if (symbol === route.symbol) return { ...route, tf };
  return { page: 'chart', symbol, tf, ...(route.view && !isIndexSymbol(symbol) ? { view: route.view } : {}) };
}

/** Screener filter conditions (pages/screenerFilters.ts encoding). */
const FILTER_PARAM = /^[A-Za-z0-9:.,;_~-]{1,2000}$/;
const MAX_SYMBOL = 32;
const pageAliases: Record<string, Page> = {
  markets: 'markets',
  market: 'markets',
  index: 'markets',
  world: 'world',
  themes: 'themes',
  theme: 'themes',
  screener: 'screener',
  groups: 'screener',
  console: 'console',
  settings: 'console',
  watchlists: 'watchlist',
  watchlist: 'watchlist',
  chart: 'chart',
  financials: 'financials',
  financial: 'financials',
  rankings: 'rankings',
  ranking: 'rankings',
  warrants: 'warrants',
  mexc: 'mexc',
};
/** Page aliases that also select a sub-view of their page (rates is the world page's default view, so no `view`). */
const viewAliases: Record<string, { page: Page; view?: 'indices' | 'commodities' | 'fx' | 'jp-bonds' }> = {
  rates: { page: 'world' },
  bonds: { page: 'world' },
};

function resolveAlias(name: string | undefined): { page: Page; view?: 'indices' | 'commodities' | 'fx' | 'jp-bonds' } | undefined {
  if (!name) return undefined;
  const withView = viewAliases[name];
  if (withView) return withView;
  const page = pageAliases[name];
  return page ? { page } : undefined;
}

export function defaultRoute(page: Page): Route {
  switch (page) {
    case 'markets':
      return { page, market: DEFAULT_MARKET };
    case 'world':
      return { page };
    case 'themes':
      return { page };
    case 'screener':
      return { page };
    case 'chart':
      return { page };
    case 'console':
      return { page };
    case 'watchlist':
      return { page };
    case 'financials':
    case 'mexc':
    case 'rankings':
    case 'warrants':
      return { page };
  }
}

/** Unwraps LINE LIFF's `liff.state` (e.g. `/atlas/?page=world` or `?symbol=2330.TW`) into params. */
export function unwrapLiffState(params: URLSearchParams): { params: URLSearchParams; path: string } {
  const state = params.get('liff.state');
  if (!state) return { params, path: '' };
  let decoded = state;
  // LIFF can double-encode the state when the endpoint URL itself carries a query.
  for (let i = 0; i < 2 && /%[0-9A-Fa-f]{2}/.test(decoded) && !decoded.includes('?'); i++) {
    try {
      decoded = decodeURIComponent(decoded);
    } catch {
      break;
    }
  }
  const hashIndex = decoded.indexOf('#');
  const withoutHash = hashIndex >= 0 ? decoded.slice(0, hashIndex) : decoded;
  const queryIndex = withoutHash.indexOf('?');
  const path = queryIndex >= 0 ? withoutHash.slice(0, queryIndex) : withoutHash;
  const inner = new URLSearchParams(queryIndex >= 0 ? withoutHash.slice(queryIndex + 1) : '');
  const merged = new URLSearchParams();
  for (const [key, value] of params) if (key !== 'liff.state' && !key.startsWith('liff.')) merged.set(key, value);
  for (const [key, value] of inner) merged.set(key, value);
  return { params: merged, path };
}

function pageFromPath(path: string): { page: Page; view?: 'indices' | 'commodities' | 'fx' | 'jp-bonds' } | undefined {
  const segments = path.split('/').filter(Boolean).map((segment) => segment.toLowerCase());
  for (let i = segments.length - 1; i >= 0; i--) {
    const found = resolveAlias(segments[i]!.replace(/\.html?$/, ''));
    if (found) return found;
  }
  return undefined;
}

/** Raw symbol text; the chart validates and resolves it (and explains invalid input). */
function cleanSymbol(value: string | null): string | undefined {
  // US share classes: BRK.B is spelled BRK-B by the data sources (.TW/.TWO codes start with a digit).
  const symbol = value?.trim().toUpperCase().replace(/^([A-Z]{1,5})\.([A-Z])$/, '$1-$2');
  return symbol ? symbol.slice(0, MAX_SYMBOL * 2) : undefined;
}

export interface ParsedRoute {
  route: Route;
  /** True when the URL should be rewritten to its canonical form (liff.state, aliases, junk). */
  rewrite: boolean;
}

export function parseRoute(search: string, fallback: Page = 'markets'): ParsedRoute {
  let raw: URLSearchParams;
  try {
    raw = new URLSearchParams(search);
  } catch {
    return { route: defaultRoute(fallback), rewrite: true };
  }
  const hadLiff = raw.has('liff.state');
  const { params, path } = unwrapLiffState(raw);
  const pageParam = params.get('page')?.trim().toLowerCase();
  const symbol = cleanSymbol(params.get('symbol'));
  const resolved = resolveAlias(pageParam) ?? pageFromPath(path);
  const page: Page = resolved?.page ?? (symbol ? 'chart' : fallback);
  let route: Route;
  if (page === 'markets') {
    const market = params.get('market')?.trim().toLowerCase();
    route = {
      page,
      market: (MARKET_KEYS as readonly string[]).includes(market ?? '') ? (market as MarketKey) : DEFAULT_MARKET,
    };
  } else if (page === 'themes') {
    const theme = params.get('theme')?.trim().toLowerCase();
    // Only `tw` is kept; `us` is the default and anything else falls back to it.
    const market = params.get('market')?.trim().toLowerCase() === 'tw' ? ({ market: 'tw' } as const) : {};
    // Only `map` is kept; the list is the default and anything else falls back to it.
    const view = (params.get('v') ?? params.get('view'))?.trim().toLowerCase() === 'map' ? ({ v: 'map' } as const) : {};
    route = { page, ...market, ...view, ...(theme && THEME_KEY.test(theme) ? { theme } : {}) };
  } else if (page === 'screener') {
    const group = params.get('group')?.trim();
    const market = params.get('market')?.trim().toLowerCase();
    const f = params.get('f')?.trim();
    const kept = market === 'tw' || market === 'us' ? { market } as const : {};
    route = params.get('view')?.trim().toLowerCase() === 'near' ? { page, view: 'near', ...kept } : { page, ...kept,
      ...(group && GROUP_KEY.test(group) ? { group } : {}), ...(f && FILTER_PARAM.test(f) ? { f } : {}) };
  } else if (page === 'console' || page === 'watchlist') {
    const list = params.get('list');
    const validList = list && /^[0-9a-f-]{36}$/i.test(list) ? list : undefined;
    const rawView = params.get('view')?.trim().toLowerCase() ?? '';
    const view: string = Object.hasOwn(CONSOLE_VIEW_ALIASES, rawView) ? CONSOLE_VIEW_ALIASES[rawView]! : rawView;
    route = page === 'watchlist' || (page === 'console' && validList)
      ? { page: 'watchlist', ...(validList ? { list: validList } : {}) }
      : { page: 'console', ...((CONSOLE_VIEWS as readonly string[]).includes(view) ? { view: view as ConsoleView } : {}) };
  } else if (page === 'mexc') {
    const market = params.get('market');
    const pair = params.get('pair');
    route = (market === 'spot' || market === 'futures') && pair && validMexcPair(market, pair)
      ? { page, market, pair } : { page };
  } else if (page === 'chart') {
    const tf = parseLaunchTimeframe(params.get('tf') ?? params.get('timeframe'));
    const rawView = params.get('view')?.trim().toLowerCase();
    const rawSessions = params.get('sessions') ?? '';
    const view = symbol && !isIndexSymbol(symbol) && (rawView === 'chips' || rawView === 'volume' || rawView === 'research' || rawView === 'notices') ? rawView : undefined;
    route = { page, ...(symbol ? { symbol } : {}), ...(tf ? { tf } : {}), ...(view ? { view } : {}),
      ...(view === 'research' ? researchComparison(symbol, params.get('benchmark'), /^\d+$/.test(rawSessions) ? Number(rawSessions) : undefined) : {}) };
  } else if (page === 'world') {
    // US rates (including the old `view=rates`) remains the default `{ page: 'world' }`.
    const view = resolved?.page === 'world' && resolved.view ? resolved.view : params.get('view')?.trim().toLowerCase();
    route = view === 'indices' || view === 'commodities' || view === 'fx' || view === 'jp-bonds' ? { page, view } : { page };
  } else if (page === 'rankings') {
    route = { page, ...(params.get('market')?.trim().toLowerCase() === 'us' ? { market: 'us' as const } : {}) };
  } else if (page === 'warrants') {
    route = { page, ...(symbol && /^(?:[0-9]{4,6}[A-Z]?\.TWO?|\^[A-Z0-9]{1,12}|IX[0-9]{4})$/.test(symbol) ? { symbol } : {}) };
  } else if (page === 'financials') {
    const p = params.get('p')?.trim().toLowerCase();
    const tf = parseLaunchTimeframe(params.get('tf') ?? params.get('timeframe'));
    const view = params.get('view')?.trim().toLowerCase();
    const statement = params.get('statement')?.trim().toLowerCase();
    const part = params.get('part')?.trim().toLowerCase();
    route = { page, ...(symbol ? { symbol } : {}), ...(tf ? { tf } : {}), ...(part === 'overview' || part === 'reports' || part === 'valuation' ? { part } : {}), ...(p === 'q' || p === 'a' ? { p } : {}), ...(view === 'chart' || view === 'table' ? { view } : {}), ...(statement === 'balance' || statement === 'cashflow' ? { statement } : {}) };
  } else route = { page };
  const canonical = serializeRoute(route);
  const current = normalizeSearch(search);
  return { route, rewrite: hadLiff || (current !== '' && current !== '?' && canonical !== current) };
}

function normalizeSearch(search: string) {
  return search.startsWith('?') ? search : search ? `?${search}` : '';
}

export function serializeRoute(route: Route): string {
  const params = new URLSearchParams();
  params.set('page', route.page);
  if (route.page === 'markets') params.set('market', route.market);
  if (route.page === 'world' && route.view) params.set('view', route.view);
  if (route.page === 'themes' && route.market) params.set('market', route.market);
  if (route.page === 'themes' && route.v) params.set('v', route.v);
  if (route.page === 'themes' && route.theme) params.set('theme', route.theme);
  if (route.page === 'screener' && route.view) params.set('view', route.view);
  if (route.page === 'screener' && route.market) params.set('market', route.market);
  if (route.page === 'screener' && route.group) params.set('group', route.group);
  if (route.page === 'screener' && route.f) params.set('f', route.f);
  if (route.page === 'watchlist' && route.list) params.set('list', route.list);
  if (route.page === 'console' && route.view) params.set('view', route.view);
  if (route.page === 'mexc' && route.market && route.pair && validMexcPair(route.market, route.pair)) {
    params.set('market', route.market);
    params.set('pair', route.pair);
  }
  if (route.page === 'chart') {
    if (route.symbol) params.set('symbol', route.symbol);
    if (route.tf) params.set('tf', route.tf);
    if (route.view && route.symbol && !isIndexSymbol(route.symbol)) {
      params.set('view', route.view);
      if (route.view === 'research') {
        const { benchmark, sessions } = researchComparison(route.symbol, route.benchmark, route.sessions);
        if (benchmark) params.set('benchmark', benchmark);
        if (sessions) params.set('sessions', String(sessions));
      }
    }
  }
  if (route.page === 'rankings' && route.market) params.set('market', route.market);
  if (route.page === 'warrants' && route.symbol) params.set('symbol', route.symbol);
  if (route.page === 'financials') {
    if (route.symbol) params.set('symbol', route.symbol);
    if (route.tf) params.set('tf', route.tf);
    if (route.part) params.set('part', route.part);
    if (route.p) params.set('p', route.p);
    if (route.view) params.set('view', route.view);
    if (route.statement) params.set('statement', route.statement);
  }
  // `^TWII` reads better unescaped and is valid in a query string.
  return `?${params.toString().replace(/%5E/gi, '^')}`;
}

export function sameRoute(a: Route, b: Route): boolean {
  return serializeRoute(a) === serializeRoute(b);
}
