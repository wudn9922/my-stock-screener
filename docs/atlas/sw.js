const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-3e8915127f14`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-EEXkjgKs.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-Ds5bFJv8.js","assets/Common-Du4T8jGs.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CFzB_eva.js","assets/ConsolePage-CjbPJ2ok.js","assets/ConsolePage-D5S0qUKe.css","assets/DailyForeignFlow-Dv2EECP8.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-Djc1gj-J.js","assets/FinancialsPage-0GOYx4LS.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-DnGm_0fb.js","assets/LiveQuotes-kZ2Cx_2K.js","assets/MarketCalendar-S9exudoB.js","assets/MarketClosures-Ce19IFZa.js","assets/MarketTiming-C5sBP1hT.js","assets/MarketsPage-BPl52NV5.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-C2pQRSEL.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-PJFwSvJH.js","assets/OfficialAlerts-6NqYjy57.js","assets/PageFooterNote-CpYJf5Xu.js","assets/PeRiverCard-Biwqv80M.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverChart-1TQOX73t.js","assets/RatesView-CVVCovQU.js","assets/RelativeStrengthPanel-2Bc1jBXn.js","assets/ReportGate-4R1ROTBM.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-DHqXX78d.js","assets/SecRadar-CabdTflh.js","assets/StaticSeriesProvider-CqWPrHOA.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-dGwOiUSM.js","assets/StockResearch-D8SMwB_Z.js","assets/ThemesPage-BqXiZJjb.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-CA_SqhUH.js","assets/VolumePanel-DFmr9pUp.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-DuR19Hr1.js","assets/WorldAssetsView-MXZaBfqN.js","assets/WorldPage-BeFBc6YT.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-CrQjIT-X.js","assets/breakouts-FjciCV06.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DMVmcPPi.js","assets/chart-h2tyZhBG.js","assets/chevron-down-YLri1517.js","assets/dataSources-DKFU83Kr.js","assets/index-D_pqcuCL.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-CRZbs3I1.js","assets/layers-FbbtgEGx.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BHiFDeNw.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-Dueyxncj.js","assets/qualityLabels-BL1ikoGt.js","assets/quoteStatus-BqGxj7zS.js","assets/rates-CSQxt-s6.css","assets/rates-DxUvW2pE.js","assets/react-DPIr46qh.js","assets/researchCandles-D1cNuvUc.js","assets/sliders-horizontal-DjqKv6OP.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-BT_iKkSA.js","assets/worldPerformance-DWYOYGH0.js"];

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
