import { lazy } from 'react';

export const DailyForeignFlow = lazy(() => import('../ui/DailyForeignFlow'));
export const StockResearch = lazy(() => import('../ui/research/StockResearch'));
export const RelativeStrengthPanel = lazy(() => import('../ui/RelativeStrengthPanel').then(module => ({ default: module.RelativeStrengthPanel })));
