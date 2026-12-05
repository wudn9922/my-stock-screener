const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-c99d72d736a8`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-iWGEtGev.js","assets/ChartEngine-rO-pV6wc.css","assets/ChartPage-7-r4Vbze.css","assets/ChartPage-DuWc9W4S.js","assets/Common-B49TSm2C.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-DIWa5_il.js","assets/ConsolePage-D5S0qUKe.css","assets/ConsolePage-DOrydn6i.js","assets/DailyForeignFlow-Bu2VwjkD.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DBNORXrK.js","assets/FinancialsPage-DAJS_bK3.js","assets/FinancialsPage-zQ0dhSRQ.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-DYCFivIs.js","assets/LiveQuotes-DfQHN9II.js","assets/MarketCalendar-CGfCt08V.js","assets/MarketClosures-bmizoYaY.js","assets/MarketTiming-TPOzqyGe.js","assets/MarketsPage-DmG3buh7.css","assets/MarketsPage-GhTu3tB4.js","assets/MexcMarketChart-BEzBgjED.js","assets/MexcMarketChart-BntWKqVV.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CaU8zVHA.js","assets/OfficialAlerts-C7tfXh3i.js","assets/PageFooterNote-BeLwZFxf.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CR7E3afy.js","assets/PeRiverChart-Cf15yaCr.js","assets/RatesView-D74-7y1B.js","assets/RelativeStrengthPanel-B2RV7f00.js","assets/ReportGate-DN3i0xFm.js","assets/ScreenerPage-CN_JvhuN.js","assets/ScreenerPage-CYFQQVhK.css","assets/SecRadar-DRcX8b2n.js","assets/StaticSeriesProvider-DiQVeSTn.js","assets/StockChartList-39MtV33R.js","assets/StockChartList-8VHfhKaK.css","assets/StockResearch-DkVaSjgs.js","assets/ThemesPage-BzuSB3kv.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-CE-A-ttq.js","assets/VolumePanel-DN71hqZM.js","assets/WarrantsPage-BVsp5Uuq.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-Cvop-rFX.js","assets/WorldPage-CofhzqT9.css","assets/WorldPage-vjD3rGxA.js","assets/analysisComparisons-CvnJVehW.js","assets/analysisComparisons-D_nmfxi1.css","assets/arrow-up-DjeSoZ-O.js","assets/breakouts-BP9JLuNF.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CD_KoRUf.js","assets/chart-h2tyZhBG.js","assets/chevron-down-Xus4OLUk.js","assets/dataSources-B7hFY7d3.js","assets/index-CsKg1z7g.css","assets/index-HMW3U0Za.js","assets/index-jh05VtuY.js","assets/indexMaParameters-By9ASseP.js","assets/layers-D0lH0PmB.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-Cu8EYHPE.js","assets/loadFailureReason-DGUI56BG.js","assets/qualityLabels-C1UljvZL.js","assets/quoteStatus-ds96t_ss.js","assets/rates-BcH7huhR.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/researchCandles-VyeUr3jX.js","assets/sliders-horizontal-De3lDBlg.js","assets/storage-bv9aEjHy.js","assets/supabase-BrCosHje.js","assets/useDialogFocus-Dmm78d2T.js","assets/worldPerformance-DWYOYGH0.js"];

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
