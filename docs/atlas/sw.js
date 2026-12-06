const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-6019db011984`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BptNGjBD.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-CxKJJnNt.js","assets/Common-Bk2CaZNP.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-WRPaF_KA.js","assets/ConsolePage-Cfu-G704.js","assets/ConsolePage-D5S0qUKe.css","assets/DailyForeignFlow-DRobXhyI.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DUmRN5Vm.js","assets/FinancialsPage-B_RsVrAD.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-CMzlT7zE.js","assets/LiveQuotes-CW0c6jcK.js","assets/MarketCalendar-DY-7SAx_.js","assets/MarketClosures-Q0VcRd6M.js","assets/MarketTiming-RBtn3ge0.js","assets/MarketsPage-CnfzWnjf.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-D3HRmNIy.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DIqSP7fs.js","assets/OfficialAlerts-BM6anS2y.js","assets/PageFooterNote-DS1nKPhY.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-DLtzUk_U.js","assets/PeRiverChart-DdL-6RNK.js","assets/RatesView-B_Iquj5J.js","assets/RelativeStrengthPanel-C0cMOGlV.js","assets/ReportGate-DtMJUj_p.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-CttRUs3a.js","assets/SecRadar-CvnEVohb.js","assets/StaticSeriesProvider-Dpgm6U1t.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-B1zqPFy2.js","assets/StockResearch-WivB60S-.js","assets/ThemesPage-BP20xYxe.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-BsBHaAAZ.js","assets/VolumePanel-Ccn2lYD3.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-DbVGwgfA.js","assets/WorldAssetsView-CpMFvOi_.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-DHDNOffW.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-CPoM4LHh.js","assets/breakouts-DBRSNsAB.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DbPfB9Pz.js","assets/chart-h2tyZhBG.js","assets/chevron-down-SruGpzdW.js","assets/dataSources-SoIcXEa3.js","assets/index-C5427kA1.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-BUWLs9bg.js","assets/layers-sHWKfCL2.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-DXEDDs3D.js","assets/loadFailureReason-BiaApO50.js","assets/qualityLabels-DsGwEfRj.js","assets/quoteStatus-BoYDwlIJ.js","assets/rates-BUCa9UUd.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-Y4V-hJbb.js","assets/sliders-horizontal-avVZmB4p.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-B4UGtj93.js","assets/worldPerformance-DWYOYGH0.js"];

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
