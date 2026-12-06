const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-97688c0d3d2c`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-AgYhn8Rl.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-C2fYG-uu.js","assets/Common-CFbXygzG.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-Cf9qO2Uo.js","assets/ConsolePage-CI1PFbM0.css","assets/ConsolePage-DnstgpCZ.js","assets/DailyForeignFlow-CcEkgvvg.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-CuOUer2R.js","assets/FinancialsPage-DIcu9vQ0.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-P4uPMCJk.js","assets/LiveQuotes-CuVgcpPf.js","assets/MarketCalendar-BtnqD424.js","assets/MarketClosures-DDeB8Im9.js","assets/MarketTiming-bghgMhyR.js","assets/MarketsPage-Cp5G4Uzk.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-B28P7f75.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CLCOPydw.js","assets/OfficialAlerts-CU_7Wg9W.js","assets/PageFooterNote-pyRrJ4ZF.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-nxJDO4NT.js","assets/PeRiverChart-CzdLvWXh.js","assets/RatesView-Cx4B8L7z.js","assets/RelativeStrengthPanel-gWW1a4NI.js","assets/ReportGate-BQ-y8y2o.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-Jt8COzqH.js","assets/SecRadar-BS5TQVjl.js","assets/StaticSeriesProvider-YCImWZac.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-BmrpZuux.js","assets/StockResearch-CZ7QxG4Z.js","assets/ThemesPage-4MBOPs7H.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-C7PB2nZD.js","assets/VolumePanel-DraOYAcv.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-qbUC8y9U.js","assets/WorldAssetsView-BhNwp9Bf.js","assets/WorldPage-CISPnglG.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-Bs0vetIH.js","assets/breakouts-3xBXKkG5.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-UvsH2beM.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CsDuBD7h.js","assets/dataSources-qa4EpyOU.js","assets/index-BBgGViNS.css","assets/index-i1ZwBQ1q.js","assets/index-jh05VtuY.js","assets/indexMaParameters-5-uzAF3n.js","assets/layers-DfIe_f1U.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-CdqOjlwT.js","assets/loadFailureReason-DKDGRTGj.js","assets/qualityLabels-d7aJl_Hq.js","assets/quoteStatus-DzI6zMo2.js","assets/rates-BE2T8jos.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-MglV_nvX.js","assets/sliders-horizontal-Ck6DuKPH.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-CKuf1c_J.js","assets/worldPerformance-DWYOYGH0.js"];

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
