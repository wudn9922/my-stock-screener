const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-b05f472de463`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-DQ-xPVwe.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-anI2qOnm.js","assets/Common-BHwHVshE.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-x5_lm1Pn.js","assets/ConsolePage-BUtdZB3P.js","assets/ConsolePage-CI1PFbM0.css","assets/DailyForeignFlow-B1mrpA6j.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-Cx6ZwYWT.js","assets/FinancialsPage-sByeHzP5.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BjAUK_jp.js","assets/LiveQuotes-CwCxU3Ka.js","assets/MarketCalendar-B4yT98HW.js","assets/MarketClosures-DIF5O8AI.js","assets/MarketTiming-Cn7g-VvM.js","assets/MarketsPage-DmG3buh7.css","assets/MarketsPage-n9X7YgvB.js","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-DVrpS3kS.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CsfiyECL.js","assets/OfficialAlerts-BctnDjS5.js","assets/PageFooterNote-BW-W8KY4.js","assets/PeRiverCard-8F2NABuV.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverChart-Cw6cHHPm.js","assets/RatesView-BnuAU6vM.js","assets/RelativeStrengthPanel-6JKwfKPt.js","assets/ReportGate-DEmPO1TM.js","assets/ScreenerPage-CYFQQVhK.css","assets/ScreenerPage-Dt_rekdd.js","assets/SecRadar-BZH4HkD0.js","assets/StaticSeriesProvider-BmYRhCvs.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-DCqa3w1x.js","assets/StockResearch-CUQWL9ZE.js","assets/ThemesPage-CX75ldeu.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-BYJj2h8G.js","assets/VolumePanel-BDUoxW4j.js","assets/WarrantsPage-3-mglbTI.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-ltBshSDU.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-Yzkzp_gP.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-IzNjsIz5.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/breakouts-pSkrpV2Z.js","assets/btcUsdtArchive-Z7Qm2BD1.js","assets/chart-h2tyZhBG.js","assets/chevron-down-CrSjWeX4.js","assets/dataSources-5r7M_Dqg.js","assets/index-BBgGViNS.css","assets/index-DO2bUDAW.js","assets/index-jh05VtuY.js","assets/indexMaParameters-D7IFWjRv.js","assets/layers-Czzcdnje.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BF-ZRqH5.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-DzPQseZC.js","assets/qualityLabels-pfWif6eq.js","assets/quoteStatus-D4fjzhp9.js","assets/rates-BiYIvkw_.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-CMN2KFxI.js","assets/sliders-horizontal-BL-yc3Oz.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-DzDVsxwM.js","assets/worldPerformance-DWYOYGH0.js"];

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
