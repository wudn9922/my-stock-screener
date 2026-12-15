import type { Route } from './routes';

export type MarketSection = 'markets' | 'world' | 'themes' | 'warrants' | 'sentiment';
type MarketRoute = Extract<Route, { page: 'markets' }>;
export interface MarketSectionRoutes {
  /** Last selected country within 大盤. */
  markets: MarketRoute;
  world: Extract<Route, { page: 'world' }>;
  themes: Extract<Route, { page: 'themes' }>;
  warrants: Extract<Route, { page: 'warrants' }>;
  sentiment: Extract<Route, { page: 'sentiment' }>;
}

/** The 市場 section a market-area route belongs to. */
export function marketSectionOf(route: Route): MarketSection | null {
  if (route.page === 'markets') return 'markets';
  return route.page === 'world' || route.page === 'themes' || route.page === 'warrants' || route.page === 'sentiment' ? route.page : null;
}

/** Remembers each section's last route (market, view, theme market and map) so a section reopens as it was left. */
export function rememberMarketSection(memory: MarketSectionRoutes, route: Route): MarketSectionRoutes {
  if (route.page === 'markets') return { ...memory, [marketSectionOf(route)!]: route };
  if (route.page === 'world') return { ...memory, world: route };
  if (route.page === 'warrants') return { ...memory, warrants: route };
  // A theme detail is not reopened; the section keeps its market and list/map choice.
  if (route.page === 'themes') return { ...memory, themes: { page: 'themes', ...(route.market ? { market: route.market } : {}), ...(route.v ? { v: route.v } : {}) } };
  return memory;
}

export const INITIAL_MARKET_SECTIONS: MarketSectionRoutes = {
  markets: { page: 'markets', market: 'tw' },
  world: { page: 'world' },
  themes: { page: 'themes' },
  warrants: { page: 'warrants' },
  sentiment: { page: 'sentiment' },
};
