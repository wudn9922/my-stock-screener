const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-fd39e8a353ec`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-IlUydXz9.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-XV21UBOy.js","assets/Common-DzcQMrjH.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CEWjR6BT.js","assets/ConsolePage-D5S0qUKe.css","assets/ConsolePage-DOkPpuUG.js","assets/DailyForeignFlow-V44B4_F1.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DsblMGoV.js","assets/FinancialsPage-BzzX6xCM.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BvOeb5-v.js","assets/LiveQuotes-CPLZ6yMP.js","assets/MarketCalendar-CcEoKkQY.js","assets/MarketClosures-gkfZZsBl.js","assets/MarketTiming-DG4YkkM6.js","assets/MarketsPage-D96YvRwb.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-Ccm1fSB_.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BNUsdylb.js","assets/OfficialAlerts-kmVOsZjI.js","assets/PageFooterNote-CNzKupSc.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-D0totolQ.js","assets/PeRiverChart-C33wjY_-.js","assets/RatesView-hdCMqqjp.js","assets/RelativeStrengthPanel-9s1seiPb.js","assets/ReportGate-ysJ1EZUl.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-O_hb3pJd.js","assets/SecRadar-D-jS9DkT.js","assets/StaticSeriesProvider-CjrCtrAY.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-BRcBsp0X.js","assets/StockResearch-CjCUUHAS.js","assets/ThemesPage-B2coH8Tb.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-DbHrt6j9.js","assets/VolumePanel-Q89SP0A2.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-Cmea_a2U.js","assets/WorldAssetsView-CJypQPxd.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-Dk0mZFpo.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-4sVwtNEU.js","assets/breakouts-BGKo6Zwk.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-Cs5IweuL.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CtXEyDzr.js","assets/dataSources-7CeqCTUY.js","assets/index-BuAZwLRu.js","assets/index-CsKg1z7g.css","assets/index-jh05VtuY.js","assets/indexMaParameters-vl3ZZdtp.js","assets/layers-hdg0w-g1.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-Cxs_0sib.js","assets/loadFailureReason-DNSc-fC4.js","assets/qualityLabels-C34PPp6M.js","assets/quoteStatus-CEYRvvxN.js","assets/rates-BVlW64uX.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-86VL_1Za.js","assets/sliders-horizontal-KUpEHGgN.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-DrGD2uTq.js","assets/worldPerformance-DWYOYGH0.js"];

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
