const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-6bdedde10ee4`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-6BocAieA.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-RrGhcvDr.js","assets/Common-D6UYrYgY.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CW63pA60.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-v8Vsj0PP.js","assets/DailyForeignFlow-XbNLrRnm.js","assets/DrawableCandleChart-B1QNbgsv.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-Cy93o6eV.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-D7JKDsT5.js","assets/LiveQuotes-B7XqCfIb.js","assets/MarketCalendar-vcNP5S0U.js","assets/MarketClosures-ljUMv-JR.js","assets/MarketTiming-CGRvO4TH.js","assets/MarketsPage-D30WVi-n.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-C_C4uim7.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DP_6SMMi.js","assets/OfficialAlerts-xoyarJYn.js","assets/PageFooterNote-4DKoryt6.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-z8bdNagK.js","assets/PeRiverChart-Cq1NynZy.js","assets/RatesView-BkubQfj2.js","assets/RelativeStrengthPanel-BgkQ5J5g.js","assets/ReportGate-CyRsrAnY.js","assets/ScreenerPage-BEBSptvY.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-TV84lTTT.js","assets/StaticSeriesProvider-DBGj4xJ3.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-XcO6Mc5z.js","assets/StockResearch-g2mJ_kmG.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-D0xT6YJN.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-C74tEhwn.js","assets/VolumePanel-CYrjCDED.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-CsyEehla.js","assets/WorldAssetsView-BdcrP6Ap.js","assets/WorldPage-CP0nsnL2.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BuWT_0Tf.js","assets/breakouts-B--iyLJf.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CQWvcG7o.js","assets/chart-h2tyZhBG.js","assets/chevron-down-DvjTtJKe.js","assets/dataSources-BH1Iqf4W.js","assets/index-BCL6TCvj.js","assets/index-I_Endgj0.css","assets/index-jh05VtuY.js","assets/indexMaParameters-Bo3bt1ZH.js","assets/layers-D7CRA-NN.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BJxXCEp_.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-BAjnT8pE.js","assets/qualityLabels-CGQ4D1JM.js","assets/quoteStatus-CmK0DWcR.js","assets/rates-Bl-87XZG.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-BqHSUsq0.js","assets/sliders-horizontal-v7j8LPmU.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-O-FTDnmt.js","assets/worldPerformance-DWYOYGH0.js"];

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
