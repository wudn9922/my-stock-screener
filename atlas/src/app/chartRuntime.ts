import { useSyncExternalStore } from 'react';
import { CachedMarketDataProvider } from '../market-data/CachedMarketDataProvider';
import { DemoProvider } from '../market-data/DemoProvider';
import { SnapshotProvider } from '../market-data/SnapshotProvider';
import { YahooProvider } from '../market-data/YahooProvider';
import { cloudSyncState } from '../cloud/startDrawingSync';
import { getChartStore } from './chartStore';
import { marketProvider } from './dataSources';
import { STATIC_HOSTING } from './HostingMode';
import { sitePreferences } from './sitePreferences';

/** Created once when the chart chunk loads, never while initializing the site shell. */
export function createChartRuntime() {
  const mobileMedia = window.matchMedia('(max-width:1099px)');
  const subscribeMobile = (cb: () => void) => {
    mobileMedia.addEventListener('change', cb);
    return () => mobileMedia.removeEventListener('change', cb);
  };
  const providers = {
    // Already IndexedDB-cached by createScreenerMarketProvider.
    market: marketProvider(),
    demo: new CachedMarketDataProvider(new DemoProvider()),
    snapshot: new CachedMarketDataProvider(new SnapshotProvider()),
    yahoo: STATIC_HOSTING ? new YahooProvider() : new CachedMarketDataProvider(new YahooProvider()),
  };
  return { mobileMedia, subscribeMobile, providers };
}

type ChartRuntime = ReturnType<typeof createChartRuntime>;
export type ProviderId = keyof ChartRuntime['providers'];

export function useChartWorkspaceState({ mobileMedia, subscribeMobile }: ChartRuntime) {
  const store = getChartStore();
  const mobile = useSyncExternalStore(subscribeMobile, () => mobileMedia.matches);
  const preferences = useSyncExternalStore(sitePreferences.subscribe, sitePreferences.get);
  const cloud = useSyncExternalStore(cloudSyncState.subscribe, cloudSyncState.get);
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot),
    symbol = state.app.activeSymbol,
    s = store.symbol(symbol),
    tf = s.preferences.timeframe;
  const providerId = state.app.provider as ProviderId;
  return { store, mobile, preferences, cloud, state, symbol, s, tf, providerId };
}
