const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-d0c422ad6599`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-DekPujnr.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-5sLuRueX.js","assets/ChartPage-7-r4Vbze.css","assets/Common-DXVX72x2.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-BhTyn_FZ.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-W9e5MVfd.js","assets/DailyForeignFlow-B5jv2Fn6.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-YuP7tDJK.js","assets/FinancialsPage-D3Gz_v-O.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-DG0Opw3R.js","assets/LiveQuotes-DsMjaCGY.js","assets/MarketCalendar-BPOJBGCu.js","assets/MarketClosures-y2HwTzE2.js","assets/MarketTiming-sMc6MDH9.js","assets/MarketsPage-COgggVC6.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-Bcn52LjO.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-B9hzq5da.js","assets/OfficialAlerts-Cg2-gdxO.js","assets/PageFooterNote-C7yL8NR-.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CkObmnBn.js","assets/PeRiverChart--BVwqFqW.js","assets/RatesView-D50BZdhH.js","assets/RelativeStrengthPanel-D5hJvWoc.js","assets/ReportGate-BfEoWupe.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-DGYfPvm-.js","assets/SecRadar-BdKI0JkG.js","assets/StaticSeriesProvider-DyUBUFUC.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-DGPKJAPn.js","assets/StockResearch-D0J0uZdO.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-DvUUyAs0.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-jABSbeSB.js","assets/VolumePanel-Cwe30POC.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-CsLiphez.js","assets/WorldAssetsView-X34yLmnL.js","assets/WorldPage-B6xGKfak.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-C6WybWlA.js","assets/breakouts-BObZ7l60.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CCh7uMHQ.js","assets/chart-h2tyZhBG.js","assets/chevron-down-DO38XGUK.js","assets/dataSources-DzjUKe3w.js","assets/index-D6T-x-iO.css","assets/index-iiOkuK9T.js","assets/index-jh05VtuY.js","assets/indexMaParameters-DlhefjzV.js","assets/layers-CkzXJgp3.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-xsWCqrL2.js","assets/loadFailureReason-BhkhlQ6y.js","assets/qualityLabels-Ddnm6e4V.js","assets/quoteStatus-DrNlOiNc.js","assets/rates-BZOyzAMA.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-BI9WvliS.js","assets/sliders-horizontal-owH3tN1Z.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-OgOxfUAF.js","assets/worldPerformance-DWYOYGH0.js"];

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
