const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-550dfbb2a635`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-ByTXF9W3.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-Bh4alvJJ.js","assets/Common-DmSIiuPa.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-ChLHmgTO.js","assets/ConsolePage-6nGBwgVm.js","assets/ConsolePage-D5S0qUKe.css","assets/DailyForeignFlow-Cq0_OYrH.js","assets/DrawableCandleChart-C76vWlng.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/FinancialsPage-bZktNSR6.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-DM8kiCXu.js","assets/LiveQuotes-so-aUgai.js","assets/MarketCalendar-CrbJFKw_.js","assets/MarketClosures-CHZ1NnzI.js","assets/MarketTiming-CZ2JZmHx.js","assets/MarketsPage-CJxRZ6Ra.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-C53631FC.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CNDzkIEr.js","assets/OfficialAlerts-D7LWbbDC.js","assets/PageFooterNote-DbG6CODb.js","assets/PeRiverCard-Bawu4ESg.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverChart-BU_gg4xE.js","assets/RatesView-BN5kihcp.js","assets/RelativeStrengthPanel-C51hJncM.js","assets/ReportGate-7tVoOLv0.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-DMoO-nnb.js","assets/SecRadar-DKM9aLIV.js","assets/StaticSeriesProvider-3eVw_369.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-D8miWOAt.js","assets/StockResearch-CYTpQGOU.js","assets/ThemesPage-CDI0U_sT.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-VtTObIB4.js","assets/VolumePanel-_w2A7hfz.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-DjB07jtA.js","assets/WorldAssetsView-DUdRMYT2.js","assets/WorldPage-BpMM-8NJ.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-B0_2ROds.js","assets/breakouts-Dtwwuk9w.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-sp_cpLax.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CbIYx6A3.js","assets/dataSources-YyB8Tw4E.js","assets/index-054_LHzc.js","assets/index-CsKg1z7g.css","assets/index-jh05VtuY.js","assets/indexMaParameters-CbHpJU9h.js","assets/layers-efFuY_RM.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CVCVxiIs.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-DkJn0hpJ.js","assets/qualityLabels-CO7nQPF0.js","assets/quoteStatus-DSX1R5Cw.js","assets/rates-B1axfKBD.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-G6WrjzSa.js","assets/sliders-horizontal-cdCkhnCK.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-BtB6jylE.js","assets/worldPerformance-DWYOYGH0.js"];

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
