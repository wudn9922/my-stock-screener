const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-0b569d979ae4`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CruElWqR.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-BJLovwE8.js","assets/Common-1CeuKwE_.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-BnIPwWqn.js","assets/ConsolePage-D5S0qUKe.css","assets/ConsolePage-lxjuq2Bc.js","assets/DailyForeignFlow-CDS4KfvY.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DeIh6BRU.js","assets/FinancialsPage-BPhG6Icb.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-CMLthoB9.js","assets/LiveQuotes-BJcnpXtO.js","assets/MarketCalendar-D7onlNya.js","assets/MarketClosures-KTbcVHau.js","assets/MarketTiming-CYEeW3xz.js","assets/MarketsPage-DmG3buh7.css","assets/MarketsPage-Duy31Pyx.js","assets/MexcMarketChart-BntWKqVV.css","assets/MexcMarketChart-DNB4a96h.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CaTmZYUT.js","assets/OfficialAlerts-D21DfQZS.js","assets/PageFooterNote-CV-jeIkn.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-D4dFa60R.js","assets/PeRiverChart-C4-p0fMF.js","assets/RatesView-BA5R3H1p.js","assets/RelativeStrengthPanel-C5qcw26D.js","assets/ReportGate-sgA97IKh.js","assets/ScreenerPage-CD_8b1vQ.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-DPAwXA2E.js","assets/StaticSeriesProvider-BcpJUOUJ.js","assets/StockChartList-8VHfhKaK.css","assets/StockChartList-CWfFo6Op.js","assets/StockResearch-Cppu3anV.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-Gzm9QLij.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-D8Et9eEE.js","assets/VolumePanel-r4ybbRLu.js","assets/WarrantsPage-C5aWhR-i.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-CzKu_VI5.js","assets/WorldPage-BvBw9kse.js","assets/WorldPage-CofhzqT9.css","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-Vy3jRHMG.js","assets/breakouts-BwfvSg03.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-GD-0_OlG.js","assets/chart-h2tyZhBG.js","assets/chevron-down-Dp72h-7e.js","assets/dataSources-BXPtOZ1G.js","assets/index-CXpwFC4U.js","assets/index-DuRT1AH8.css","assets/index-jh05VtuY.js","assets/indexMaParameters-Qh-mTsJy.js","assets/layers-wNYoO2bG.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-gcAnbeta.js","assets/loadFailureReason-C9OGbkeo.js","assets/qualityLabels-CYEdn0IO.js","assets/quoteStatus-D2iAMs5i.js","assets/rates-BWYGaW9Q.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-F0G4tmT5.js","assets/sliders-horizontal-Bt_HE-Za.js","assets/storage-BT3EAGCm.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-Bi-qUJAD.js","assets/worldPerformance-DWYOYGH0.js"];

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
