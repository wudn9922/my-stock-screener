const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-ffa32015e659`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-Dhd6qIn3.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-fZk--GQD.js","assets/Common-CGPZsiK5.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-BRIM3mnE.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-DkOYlZPC.js","assets/DailyForeignFlow-CV0lkd-G.js","assets/DrawableCandleChart-BiqFG0C7.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-u_S9wqjS.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BNMphf2g.js","assets/LiveQuotes-CWP0veAC.js","assets/MarketCalendar-D-XNvZwI.js","assets/MarketClosures-30gMg30_.js","assets/MarketTiming-aO6kvj5E.js","assets/MarketsPage-BwoCUc9u.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-DGPt0IdR.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BqyXlPfE.js","assets/OfficialAlerts-C4KYnYRS.js","assets/PageFooterNote-BZu0NNUX.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-ORFn_1qu.js","assets/PeRiverChart-B0kGzTG7.js","assets/RatesView-WU4vQ4BS.js","assets/RelativeStrengthPanel-STDsbq1i.js","assets/ReportGate-Dr9arAeS.js","assets/ScreenerPage-BcfDE94z.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-BI8PQlrq.js","assets/StaticSeriesProvider-6wQUf_zX.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-BF5EOLwc.js","assets/StockResearch-DybU-mSC.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-DfixBFSC.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-BwxA7aup.js","assets/VolumePanel-BBvclhW7.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-CqgWOOdP.js","assets/WorldAssetsView-ferfOPuI.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-DQs0cZNz.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BAUMeqcT.js","assets/breakouts-DY8lZqye.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CKC_-qnp.js","assets/chart-h2tyZhBG.js","assets/chevron-down-N9k8VgNw.js","assets/dataSources-JfA5bq8O.js","assets/index-DTh7w41A.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-dL47iMRD.js","assets/layers-B9J0xIt8.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-B9aidUKB.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-8DmgHZKE.js","assets/qualityLabels-C7GzAZji.js","assets/quoteStatus-CKNvid40.js","assets/rates-CSQxt-s6.css","assets/rates-CtxTln4h.js","assets/react-DPIr46qh.js","assets/researchCandles-B5yapWMq.js","assets/sliders-horizontal-BKlii1On.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-B8xbmse0.js","assets/worldPerformance-DWYOYGH0.js"];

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
