const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-891a732325b5`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-Dh92qOV6.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-ejwVBsWz.js","assets/Common-BNCt0ZEy.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CqnGxioG.js","assets/ConsolePage-BUh2oftn.js","assets/ConsolePage-D5S0qUKe.css","assets/DailyForeignFlow-Dv1kDLQB.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DNLGutIR.js","assets/FinancialsPage-ClwgLz2w.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-Y-CdgLps.js","assets/LiveQuotes-CKfJiiS5.js","assets/MarketCalendar-BWY8uFiu.js","assets/MarketClosures-0WiNhfW0.js","assets/MarketTiming-CVwMdXmx.js","assets/MarketsPage-DcaPeFMK.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-50nQJxgi.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-1guEax_U.js","assets/MiniChart-4yIdjprr.css","assets/OfficialAlerts-KyTV47Ht.js","assets/PageFooterNote-B_nrsiCJ.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CxT5q1yv.js","assets/PeRiverChart-BN8j3nu8.js","assets/RatesView-CXnRzshO.js","assets/RelativeStrengthPanel-CkEjHWYr.js","assets/ReportGate-B1zQQM8h.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-oBi6ETyZ.js","assets/SecRadar-DGHEqUz6.js","assets/StaticSeriesProvider-gx3j8MG0.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-LoBbsLiQ.js","assets/StockResearch-8Q0iS6vw.js","assets/ThemesPage-Bq2sdbMj.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BGrg2Nn8.js","assets/TimeChart-BNf67rvU.css","assets/VolumePanel-CchRKFF2.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-jxY8baTs.js","assets/WorldAssetsView-cNJ_eUQq.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-TuS2agLO.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-DOWKcQno.js","assets/breakouts-DbSUyIAy.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DY9MuRM7.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CKKDjUbf.js","assets/dataSources-B1IJdD5C.js","assets/index-CfNIP0NY.js","assets/index-CsKg1z7g.css","assets/index-jh05VtuY.js","assets/indexMaParameters-BSHIWdNe.js","assets/layers-BWRHGiMQ.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-DdwDED6o.js","assets/loadFailureReason-DDmqeRHN.js","assets/qualityLabels-CsWVl-yi.js","assets/quoteStatus-BIDnuAtH.js","assets/rates-CSQxt-s6.css","assets/rates-CozlFGrb.js","assets/react-DPIr46qh.js","assets/researchCandles-CgRgX1-T.js","assets/sliders-horizontal-iN4g7xSZ.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-CVLxW5Kr.js","assets/worldPerformance-DWYOYGH0.js"];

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
