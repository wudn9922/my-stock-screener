const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-5844806e2373`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BLNFmuP6.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-CnZ7Ap_3.js","assets/Common-CjDYLUrs.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-C9rQ2LTY.js","assets/ConsolePage-D5S0qUKe.css","assets/ConsolePage-Lc8-JHoO.js","assets/DailyForeignFlow-CPba3hKd.js","assets/DrawableCandleChart-BFBmmiyq.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-CGcFPxFO.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BvVdcT2u.js","assets/LiveQuotes-BSlIlzbH.js","assets/MarketCalendar-WK1eq9Mc.js","assets/MarketClosures-KxRAQJQb.js","assets/MarketTiming-YOmaew0f.js","assets/MarketsPage-DXuBPISb.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-BoTWzXSB.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DX8tn43e.js","assets/OfficialAlerts-BRWToiCV.js","assets/PageFooterNote-CUXIw6EK.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CZxiq9HU.js","assets/PeRiverChart-BJil1icn.js","assets/RatesView-DpCgClQo.js","assets/RelativeStrengthPanel-C1cqzpRS.js","assets/ReportGate-C3qdXvjI.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-D-kpT4df.js","assets/SecRadar-CNwCxfdU.js","assets/StaticSeriesProvider-CRfnjFtG.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-CSRaWQf2.js","assets/StockResearch-BHHLqpiP.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-DWEnPJm5.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-DzAlHyVl.js","assets/VolumePanel-D8W8wdNT.js","assets/WarrantsPage-4ROuK603.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-Dmb_xPS1.js","assets/WorldPage-CWX2NhIO.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BseBHF-s.js","assets/breakouts-DA-MGQjs.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BeunYzEZ.js","assets/chart-h2tyZhBG.js","assets/chevron-down-BYJ46_Qq.js","assets/dataSources-CWlLqWL_.js","assets/index-CsKg1z7g.css","assets/index-CvPrWhL8.js","assets/index-jh05VtuY.js","assets/indexMaParameters-D6tNEBfj.js","assets/layers-PHAtaIOL.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-z5EcpVEk.js","assets/loadFailureReason-CaVIarYH.js","assets/qualityLabels-DDi1Z3xb.js","assets/quoteStatus-CvNNRqwb.js","assets/rates-BDIUExFf.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-72B0RZdr.js","assets/sliders-horizontal-CaZUyPCj.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-BMudaKJw.js","assets/worldPerformance-DWYOYGH0.js"];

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
