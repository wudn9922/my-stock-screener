const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-42cd833644c0`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BomHXKwC.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-Dd8_eQCI.js","assets/Common-ghF4RX17.css","assets/Common-yBIgRJLf.js","assets/ConsoleDialog-CtaEqF0n.js","assets/ConsolePage-8qgprmDc.js","assets/ConsolePage-CI1PFbM0.css","assets/DailyForeignFlow-CaPLLUrE.js","assets/DrawableCandleChart-Cj41VUuh.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-CWRM2MZL.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BWzZcCyy.js","assets/LiveQuotes-DplTxzMH.js","assets/MarketCalendar-CmxZQMVw.js","assets/MarketClosures-DbVqYij2.js","assets/MarketTiming-DuQg1Pfw.js","assets/MarketsPage-DmG3buh7.css","assets/MarketsPage-IVqkeHb7.js","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-xjtgYAhB.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-Dy6OuVcx.js","assets/OfficialAlerts-jFeM5GIs.js","assets/PageFooterNote--WJEdj7e.js","assets/PeRiverCard-BP1X9PWZ.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverChart-BPL4cK4H.js","assets/RatesView-CkCPi3Wl.js","assets/RelativeStrengthPanel-BHvlGCy1.js","assets/ReportGate-DSs6cAxz.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-DywYoitO.js","assets/SecRadar-DARijpGY.js","assets/StaticSeriesProvider-D56vVhRL.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-D7CrdOFD.js","assets/StockResearch-DyC7bwUT.js","assets/ThemesPage-C6H0MU0a.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-B0Cl9dqC.js","assets/TimeChart-BNf67rvU.css","assets/VolumePanel-CgcKJ27j.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-ddt-a9nX.js","assets/WorldAssetsView-B_sRNICq.js","assets/WorldPage-BMM-0Vjh.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-xIMrazSK.js","assets/breakouts-BtRkIOUA.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CaJQubDE.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CjKQN_Bn.js","assets/dataSources-C2V0G5fy.js","assets/index-DikeAiqf.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-LrI2oBZH.js","assets/layers-Dobjwmry.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BoZwHEKp.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-DBDulDWo.js","assets/qualityLabels-qYL3K6xd.js","assets/quoteStatus-BJM2XVC1.js","assets/rates-CSQxt-s6.css","assets/rates-_lQhZSSK.js","assets/react-DPIr46qh.js","assets/researchCandles-BcvJl_EO.js","assets/sliders-horizontal-DQ0OSH_m.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-DNYcAi8i.js","assets/worldPerformance-DWYOYGH0.js"];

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
