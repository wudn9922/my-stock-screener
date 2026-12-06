const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-676561f51aa8`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CFoxS8eH.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-DkO_qpAq.js","assets/Common-ghF4RX17.css","assets/Common-x0iXSrbz.js","assets/ConsoleDialog-Dqw7MG0H.js","assets/ConsolePage-B8sLe8Rv.js","assets/ConsolePage-CI1PFbM0.css","assets/DailyForeignFlow-B3ZKLJSI.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DsYhcNAM.js","assets/FinancialsPage-CqaM6qvv.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-CKoj2RKE.js","assets/LiveQuotes-DFY3ImD-.js","assets/MarketCalendar-Cm19LgoY.js","assets/MarketClosures-_mlP995B.js","assets/MarketTiming-uCtfbH8Z.js","assets/MarketsPage-B8WCHaug.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-1NFgU5Bk.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-uRCK4j_3.js","assets/OfficialAlerts-ZAwnbtv1.js","assets/PageFooterNote-FAsBsR4j.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-IikcJuXQ.js","assets/PeRiverChart-DELs15oz.js","assets/RatesView-Ckd4ifSV.js","assets/RelativeStrengthPanel-BEWuOO9h.js","assets/ReportGate-CjPl5H93.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-ZfPlDu1n.js","assets/SecRadar-0jl3BZun.js","assets/StaticSeriesProvider-BsLyMEY6.js","assets/StockChartList--RkTz4DX.js","assets/StockChartList-8VHfhKaK.css","assets/StockResearch-CgS-cGRh.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-DjH1yyBT.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-DC4KC0-a.js","assets/VolumePanel-BFS99nX6.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-CRdZPjJo.js","assets/WorldAssetsView-CtpVecej.js","assets/WorldPage-7vJ_1eMG.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BiquXIn7.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-USAIa988.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-C9rwVuQt.js","assets/chart-h2tyZhBG.js","assets/chevron-down-D_QIwS4X.js","assets/dataSources-PSzBg1Bj.js","assets/index-CRCSR0UT.js","assets/index-D6T-x-iO.css","assets/index-jh05VtuY.js","assets/indexMaParameters-BYPpERFb.js","assets/layers-ImMgh2Xf.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-AWOu4tOY.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-CREnNaYX.js","assets/qualityLabels-sGx41rcp.js","assets/quoteStatus-DNwR4AKb.js","assets/rates-B-ChuufB.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-CAUq6F0C.js","assets/sliders-horizontal-jN0JWie4.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-aZaECNHQ.js","assets/worldPerformance-DWYOYGH0.js"];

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
