const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-ae7c412000ab`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BvNflNrR.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-CHI2tvsn.js","assets/Common-BdTpqlD8.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-DYMhpEKa.js","assets/ConsolePage-Bj6nFEzW.js","assets/ConsolePage-D5S0qUKe.css","assets/DailyForeignFlow-DjZI9kp-.js","assets/DrawableCandleChart-Cl69PFqq.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-ehkaUgkU.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BiRF-B2K.js","assets/LiveQuotes-9j6xsvtr.js","assets/MarketCalendar-CmeANdF7.js","assets/MarketClosures-Ji5pTTRq.js","assets/MarketTiming-DsszmjMY.js","assets/MarketsPage-BSJRz4ev.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-CQwaw9UR.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CeimW-HG.js","assets/OfficialAlerts-DbW239Vb.js","assets/PageFooterNote-C2_7vqHl.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CurjZLDm.js","assets/PeRiverChart-D8zdRgVm.js","assets/RatesView-R9osIkFi.js","assets/RelativeStrengthPanel-Cub8RPAL.js","assets/ReportGate-Cr8Z6-x8.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-Dgcdr_Aj.js","assets/SecRadar-DQBWj6F8.js","assets/StaticSeriesProvider-D49LYV02.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-ByX4Umyl.js","assets/StockResearch-BQ0CQ5FK.js","assets/ThemesPage-B2ROYYlF.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-ULLWMvRf.js","assets/VolumePanel-Oje5MXA5.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-DLPm4lRZ.js","assets/WorldAssetsView-BhK_ZWjf.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-D-MAFHu_.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BqKWa8Ma.js","assets/breakouts-BbRRzpqH.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-uCqO5oev.js","assets/chart-h2tyZhBG.js","assets/chevron-down-DFUppE8R.js","assets/dataSources--YW5ITRH.js","assets/index-BsU6-QlX.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-Es28QEFS.js","assets/layers-BQ2Aek7J.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-Cwh7Rn63.js","assets/loadFailureReason-BK2VAPfW.js","assets/qualityLabels-BQc-pytC.js","assets/quoteStatus-D9UcbNmF.js","assets/rates-CNOfDV0Z.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-sWIxFaR1.js","assets/sliders-horizontal-DUVVyJQx.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-B_upkMuj.js","assets/worldPerformance-DWYOYGH0.js"];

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
