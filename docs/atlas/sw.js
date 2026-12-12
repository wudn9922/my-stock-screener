const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-30c38a7d67be`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CrWz7Lf2.css","assets/ChartEngine-qNaoN3ph.js","assets/ChartPage-CfFu-iwh.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPePane-D7gNf39v.js","assets/Common-Lq5jOmO9.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-CEGm2yt3.js","assets/ConsolePage-CL53zk3k.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-YN1iGlSo.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-Db03FEBR.js","assets/EntrySimulator-CNL_4xoB.css","assets/EntrySimulator-ClAwa6J7.js","assets/FinancialsPage-ByEoRpt-.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-B9qY8V9r.js","assets/LiveQuotes-B-5C11iY.js","assets/MarketCalendar-C2Kszpqz.js","assets/MarketClosures-DFrbKsrf.js","assets/MarketTiming-GPpV8ycr.js","assets/MarketsPage-6crP39m9.js","assets/MarketsPage-BST3fgTu.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-DUAAQ_hr.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-CkQj7oG8.js","assets/OfficialAlerts-zAC93SJI.js","assets/PageFooterNote-QqK1z7wx.js","assets/PeRiverCard-CP6wCNnF.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverChart-QKWIcSMm.js","assets/RatesView-DoU71aUY.js","assets/RelativeStrengthPanel-B-l0arCT.js","assets/ReportGate-DeXvxCVH.js","assets/ScreenerPage-CIMQe3az.css","assets/ScreenerPage-CR4VxR8j.js","assets/SecRadar-C_xfrEFU.js","assets/StaticSeriesProvider-CWYGXkKA.js","assets/StockChartList-Bz7N1IN5.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-1E6FvNXZ.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-vWhkmiUa.js","assets/TimeChart-B00U_606.js","assets/TimeChart-BNf67rvU.css","assets/VolumePanel-B9RFVZbi.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-DEBD4Il0.js","assets/WorldAssetsView-DkCaO8rx.js","assets/WorldPage-D9_A8N-t.js","assets/WorldPage-DYr2PJoi.css","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-BUVUUd2k.js","assets/breakouts-BWT6x5qe.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-TcLp-wMe.js","assets/chart-GTtYNbSF.js","assets/chevron-down-Bm9i52ie.js","assets/dataSources-TfH9xq6p.js","assets/index-B9wrEnNe.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-BFGdstnD.js","assets/indexMaParameters-CCa5lsf_.js","assets/industryNames-C9L1Q4bg.js","assets/layers-BD2XJ7xE.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-B5i_SEG2.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-C4gxVXVy.js","assets/qualityLabels-NEMq4F_e.js","assets/quoteStatus-BGBvrfUV.js","assets/rates-CSQxt-s6.css","assets/rates-Dlu42ZU6.js","assets/react-DPIr46qh.js","assets/sliders-horizontal-BXdn7jnx.js","assets/storage-DECjFD06.js","assets/store-CsTq6u1H.js","assets/supabase-BrCosHje.js","assets/twChips-D-rSdsq-.js","assets/useDialogFocus-Cug2grO0.js","assets/workspace-Bir3-pZA.js","assets/workspace-CIvdokPF.css","assets/worldPerformance-DtHNJQe3.js"];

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
