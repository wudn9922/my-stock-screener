const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-f6cb32cebb2b`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CD4Vf7dT.js","assets/ChartEngine-CrWz7Lf2.css","assets/ChartPage-4xe-fa8J.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPePane-B-irm8UR.js","assets/Common-DvRC0626.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-DchZ7Gt8.js","assets/ConsolePage-DwM3x9AA.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-B9Xet-KS.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-YQkaug58.js","assets/EntrySimulator-6nu0LDxO.js","assets/EntrySimulator-CNL_4xoB.css","assets/FinancialsPage-CRqHoTej.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BO9bIva5.js","assets/LiveQuotes-BH2PzQI6.js","assets/MarketCalendar-D4FSD6yK.js","assets/MarketClosures-CmgZSo5e.js","assets/MarketTiming-D8xOrs6q.js","assets/MarketsPage-BST3fgTu.css","assets/MarketsPage-TIFrVoQJ.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-DP5qeo1O.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DAHs20Ld.js","assets/OfficialAlerts-C73q0H7w.js","assets/PageFooterNote-CNi7N49E.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-DvEt93e-.js","assets/PeRiverChart-A3GjdABg.js","assets/RatesView-DkWB6nIe.js","assets/RelativeStrengthPanel-hE_PyUhS.js","assets/ReportGate-DGveNn8G.js","assets/ScreenerPage-CIMQe3az.css","assets/ScreenerPage-ioT_JfoU.js","assets/SecRadar-CtIMvxLM.js","assets/StaticSeriesProvider-BwKquoEP.js","assets/StockChartList-CXIaYK7G.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-BdwQeic8.js","assets/ThemesPage-BWM1Zsb_.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-C4-mrbCo.js","assets/VolumePanel-CRa3gtWI.js","assets/WarrantsPage-4mdW6iMW.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-CL0oCIOu.js","assets/WorldPage-DYr2PJoi.css","assets/WorldPage-Ls9gAPzM.js","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-CGycIAQW.js","assets/breakouts-CubcaWpX.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BRVi_TSo.js","assets/chart-GTtYNbSF.js","assets/chevron-down-ZLd9pS9M.js","assets/dataSources-8H9Os78z.js","assets/index-Bs0uYVcV.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-BQTwDQEZ.js","assets/indexMaParameters-BvYw87Cg.js","assets/industryNames-C9L1Q4bg.js","assets/layers-CcoPM_CN.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-CoCkpHXw.js","assets/loadFailureReason-Csms1VYd.js","assets/qualityLabels-Dcw6qNMe.js","assets/quoteStatus-CnGOF6h4.js","assets/rates-B9eHVTTq.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/sliders-horizontal-38-VSGmr.js","assets/storage-DECjFD06.js","assets/store-4niaVr84.js","assets/supabase-BrCosHje.js","assets/twChips-Vf12TpAN.js","assets/useDialogFocus-DKhPOC_7.js","assets/workspace-CIvdokPF.css","assets/workspace-DMF-a-ji.js","assets/worldPerformance-MCxKtet2.js"];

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
