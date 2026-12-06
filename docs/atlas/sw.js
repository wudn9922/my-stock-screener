const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-ee66b020a977`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-ChCvLqTI.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-BPHjlSBE.js","assets/Common-DDK6BXU3.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CYV0Wf2s.js","assets/ConsolePage-C1r1nA1f.js","assets/ConsolePage-CI1PFbM0.css","assets/DailyForeignFlow-CQ0FBSH8.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-CmlhTh1Q.js","assets/FinancialsPage-DeooYn8C.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-CKi7mgqZ.js","assets/LiveQuotes-XA7AsGAW.js","assets/MarketCalendar-CCftauen.js","assets/MarketClosures-D2jcrGq6.js","assets/MarketTiming-tg2ciDJj.js","assets/MarketsPage-Cwp-VM5g.js","assets/MarketsPage-DmG3buh7.css","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-D1x1GFbI.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DxpcgO1R.js","assets/OfficialAlerts-B-en0TCQ.js","assets/PageFooterNote-ClxY4FAw.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CkWtucBM.js","assets/PeRiverChart-BzQ-K7rD.js","assets/RatesView-DuWSzG9_.js","assets/RelativeStrengthPanel-Mqz29u0W.js","assets/ReportGate-sfDHIBXX.js","assets/ScreenerPage-1fBjvyWL.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-CWYKkeGW.js","assets/StaticSeriesProvider-BoE2wFQG.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-DEcwoMJ4.js","assets/StockResearch-C0atlRRl.js","assets/ThemesPage-Bz8AewTi.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-ChbnV2sG.js","assets/VolumePanel-B3ghvFlt.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-xqODk5GE.js","assets/WorldAssetsView-C4Bk5SCW.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-rgcD5mWC.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-BU2k0yfs.js","assets/breakouts-CuagTQXT.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CDyzqxnM.js","assets/chart-h2tyZhBG.js","assets/chevron-down-Dhy5qqSM.js","assets/dataSources-BmTEJHEf.js","assets/index-D3jxBDTe.js","assets/index-D6T-x-iO.css","assets/index-jh05VtuY.js","assets/indexMaParameters-DiT2c-ZJ.js","assets/layers-DVEqJtFB.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-CmQ3CrpU.js","assets/loadFailureReason-je2klkPo.js","assets/qualityLabels-CHMWSbXI.js","assets/quoteStatus-VLGe7UCw.js","assets/rates-CSQxt-s6.css","assets/rates-D56bMB_u.js","assets/react-DPIr46qh.js","assets/researchCandles-zbo8K7Sy.js","assets/sliders-horizontal-CXRRRKbv.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-BNOmojfk.js","assets/worldPerformance-DWYOYGH0.js"];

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
