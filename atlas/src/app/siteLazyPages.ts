import { lazy } from 'react';

export const MarketsPage = lazy(() => import('../pages/MarketsPage'));
export const WorldPage = lazy(() => import('../pages/WorldPage'));
export const ThemesPage = lazy(() => import('../pages/ThemesPage'));
export const SentimentPage = lazy(() => import('../pages/SentimentPage'));
export const WarrantsPage = lazy(() => import('../pages/WarrantsPage'));
export const ScreenerPage = lazy(() => import('../pages/ScreenerPage'));
// Not in the bottom bar; opened from the chart header (financials of the chart's symbol).
export const MexcMarketChart = lazy(() => import('../holdings/MexcMarketChart').then(({ MexcMarketChart: component }) => ({ default: component })));
export const FinancialsPage = lazy(() => import('../pages/FinancialsPage'));
// The workspace (engine, drawings, panels) loads only when the chart opens.
export const ChartPage = lazy(() => import('./ChartPage'));
export const ConsolePage = lazy(() => import('../pages/ConsolePage'));
