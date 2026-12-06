const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-03e8e5f4661c`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-DbmyG8r_.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-fX_BMsSf.js","assets/Common-8-zvqzNh.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CEYNRjiy.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-CKUd1hN3.js","assets/DailyForeignFlow-7zlRr3B_.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-l9L-ul_Q.js","assets/FinancialsPage-Bml9TK7H.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-Df3chCa8.js","assets/LiveQuotes-BPgyVaqf.js","assets/MarketCalendar-BcuazVjD.js","assets/MarketClosures-BxtPOdu-.js","assets/MarketTiming-DzAwvsHO.js","assets/MarketsPage-DmG3buh7.css","assets/MarketsPage-ZnEITHEG.js","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-CzC5prEP.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CEeQCzxm.js","assets/OfficialAlerts-Dmc-fZ2O.js","assets/PageFooterNote-5iwb9Wv8.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CnP3deiV.js","assets/PeRiverChart-D4ViPxwd.js","assets/RatesView-Bwj1KDh1.js","assets/RelativeStrengthPanel-BvRfGnFE.js","assets/ReportGate-3M4RaxMs.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-DQvhZKve.js","assets/SecRadar-Dhp8Lr-g.js","assets/StaticSeriesProvider-CFW6XJQx.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-BNXDIbo5.js","assets/StockResearch-Bnd-JrSk.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-Do6vm4zj.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-CE4tUD3r.js","assets/VolumePanel-D-ocwl3e.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-VBRwMvhC.js","assets/WorldAssetsView-B6D6qokZ.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-MW8Vol8M.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-DNrI4_79.js","assets/breakouts-Bv7LuQyq.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-Mkjb_HYY.js","assets/chart-h2tyZhBG.js","assets/chevron-down-BfbB4ons.js","assets/dataSources-C_NdKNI6.js","assets/index-C0Fmt1e1.js","assets/index-I_Endgj0.css","assets/index-jh05VtuY.js","assets/indexMaParameters-CTcGzAnx.js","assets/layers-Duemm8fd.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-DdvyqYg0.js","assets/loadFailureReason-CT--QcXt.js","assets/qualityLabels-UlnoVTyI.js","assets/quoteStatus-D-4MwpmR.js","assets/rates-BECym5LB.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-CPNWxc4f.js","assets/sliders-horizontal-DlgPRupT.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-485JIAGm.js","assets/worldPerformance-DWYOYGH0.js"];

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
