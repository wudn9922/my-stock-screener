const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-77cdecea6483`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-DDVzQEaX.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-GJwNbhJk.js","assets/Common-5cU9-UNJ.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-B7-efMOR.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-OO57oFlC.js","assets/DailyForeignFlow-STsbTggS.js","assets/DrawableCandleChart-Ca2tjGZY.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-BBnNHhnc.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BQ1PURkG.js","assets/LiveQuotes-CAuGoe4-.js","assets/MarketCalendar-Cc6hSsa1.js","assets/MarketClosures-DYv8LWv0.js","assets/MarketTiming-Cs0yPLo0.js","assets/MarketsPage-BmBR6B6O.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BRlQD8uw.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-_qMIaagx.js","assets/OfficialAlerts-BvZ2OjWm.js","assets/PageFooterNote-Ctz3F__s.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CWePLhfJ.js","assets/PeRiverChart-P3kQin4s.js","assets/RatesView-BCRVl2ZI.js","assets/RelativeStrengthPanel-BOsn7Q6k.js","assets/ReportGate-Dkzd5vrF.js","assets/ScreenerPage-CWWI8rnn.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-BZI44tn0.js","assets/StaticSeriesProvider-B0xITMi7.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-D_N6pDgZ.js","assets/StockResearch-m3GivQHM.js","assets/ThemesPage-C8OVU4da.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-Bijch6eN.js","assets/VolumePanel-CqDwtLDp.js","assets/WarrantsPage-BuOPAfuq.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-hPGymeBv.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-g4ONm86c.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-PZubwADp.js","assets/breakouts-BavsJjgj.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DJNEGg0j.js","assets/chart-h2tyZhBG.js","assets/chevron-down-BU29UtJS.js","assets/dataSources-ChRnVcFZ.js","assets/index-DPR-wF7P.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-DaXc1l_Z.js","assets/layers-n_15dL5R.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BPmDkIvM.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-DCXi4Yfi.js","assets/qualityLabels-OLwk6Agj.js","assets/quoteStatus-DpKHI4vb.js","assets/rates-CSQxt-s6.css","assets/rates-CuIOY1IV.js","assets/react-DPIr46qh.js","assets/researchCandles-DTz6DcM1.js","assets/sliders-horizontal-DobnLuhe.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-D4OmMLwh.js","assets/worldPerformance-DWYOYGH0.js"];

function isInScope(url) {
  return url.origin === scopeRoot.origin && url.pathname.startsWith(scopePath);
}

function isApiPath(pathname) {
  return pathname.startsWith('/api/') || pathname.startsWith(`${scopePath}api/`);
}

function isCacheableAsset(url) {
  if (!isInScope(url) || isApiPath(url.pathname)) return false;
  return (
    url.pathname.startsWith(assetsPath) ||
    url.pathname === new URL('startup.js', scopeRoot).pathname ||
    url.pathname === manifestURL.pathname ||
    iconURLs.some((iconURL) => url.pathname === iconURL.pathname)
  );
}

function extractBuildAssets(html) {
  const assets = new Map();
  for (const match of html.matchAll(/(?:src|href)\s*=\s*["']([^"']+)["']/gi)) {
    try {
      const url = new URL(match[1], scopeRoot);
      if (isCacheableAsset(url)) assets.set(url.href, url);
    } catch {
      // Ignore malformed or unsupported references in the generated HTML.
    }
  }
  return [...assets.values()];
}

async function fetchAndCache(cache, url) {
  const response = await fetch(new Request(url.href, { method: 'GET', credentials: 'same-origin' }));
  const responseURL = new URL(response.url || url.href);
  if (!response.ok || !isInScope(responseURL) || isApiPath(responseURL.pathname)) {
    throw new Error(`Could not cache scoped app resource: ${url.href}`);
  }
  await cache.put(url.href, response.clone());
  return response;
}

self.addEventListener('install', (event) => {
  if (SCREENER_MEMORY_ONLY) { event.waitUntil(self.skipWaiting()); return; }
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      const response = await fetchAndCache(cache, scopeRoot);
      const html = await response.clone().text();
      const resources = new Map(
        [manifestURL, ...iconURLs, ...extractBuildAssets(html), ...BUILD_ASSETS.map(path => new URL(path, scopeRoot))]
          .filter(isCacheableAsset)
          .map((url) => [url.href, url]),
      );
      await Promise.all(
        [...resources.values()].map((url) => fetchAndCache(cache, url)),
      );
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys())
        if (name.startsWith(CACHE_PREFIX) && (SCREENER_MEMORY_ONLY || name !== CACHE)) await caches.delete(name);
      await self.clients.claim();
    })(),
  );
});

self.addEventListener('fetch', (event) => {
  if (SCREENER_MEMORY_ONLY) return;
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || !isInScope(url) || isApiPath(url.pathname)) return;

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(async () => {
        const cache = await caches.open(CACHE);
        return (await cache.match(scopeRoot.href)) ?? new Response('Offline', { status: 503 });
      }),
    );
    return;
  }

  if (isCacheableAsset(url))
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE);
        const hit = await cache.match(request, { ignoreVary: true });
        if (hit) return hit;
        const response = await fetch(request);
        const responseURL = new URL(response.url || request.url);
        if (response.ok && isInScope(responseURL) && !isApiPath(responseURL.pathname))
          await cache.put(request, response.clone());
        return response;
      })(),
    );
});
