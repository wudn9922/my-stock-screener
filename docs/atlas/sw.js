const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-633fccdb55c4`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CrWz7Lf2.css","assets/ChartEngine-DPxshGGA.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPage-D3vpq1Wg.js","assets/ChartPePane-be2PIpFp.js","assets/Common-CID-X7gm.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-BIXVQlQv.js","assets/ConsolePage-12sNbiUv.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-XxMoyS4C.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-C-YPN53Z.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/EntrySimulator-BhgckZNE.js","assets/EntrySimulator-CNL_4xoB.css","assets/FinancialsPage-BWSkQEmx.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-GflGgOCM.js","assets/LiveQuotes-Coqp6MfE.js","assets/MarketCalendar-BHE-Huf4.js","assets/MarketClosures-C_NMZ9Tb.js","assets/MarketTiming-DWpKgRsF.js","assets/MarketsPage-BST3fgTu.css","assets/MarketsPage-Dqwd7pMj.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-CFZZu2ic.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-SW5qDLXT.js","assets/OfficialAlerts-BSb5roAu.js","assets/PageFooterNote-CBAg6JWk.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-pwEwDE2Y.js","assets/PeRiverChart-Bsh-p97_.js","assets/RatesView-BsWGKIJc.js","assets/RelativeStrengthPanel-Sojtoj7R.js","assets/ReportGate-CmuMs62d.js","assets/ScreenerPage-BMwXC0Z-.js","assets/ScreenerPage-CIMQe3az.css","assets/SecRadar-6uYC1JKq.js","assets/StaticSeriesProvider-DhJZGGLJ.js","assets/StockChartList-H5UGqdqf.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-4g0SsMmu.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-D3TRfywB.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-C05ROI1F.js","assets/VolumePanel-2a5VPLeU.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-C_MtCPEv.js","assets/WorldAssetsView-DqXiLfxH.js","assets/WorldPage-DYr2PJoi.css","assets/WorldPage-DspzpDwq.js","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-BOrCaQBy.js","assets/breakouts-BgjnXL_K.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-COMnqy3P.js","assets/chart-GTtYNbSF.js","assets/chevron-down-C2F54PEJ.js","assets/dataSources-D16PBp4O.js","assets/index-Dp3stJnt.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-c0bRNqiW.js","assets/indexMaParameters-BJ6QpOxk.js","assets/industryNames-C9L1Q4bg.js","assets/layers-D7pICiwg.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-C7xbVt2I.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-gowWydvk.js","assets/qualityLabels-cb7L86oP.js","assets/quoteStatus-7sipqnJj.js","assets/rates-CSQxt-s6.css","assets/rates-ykzDbGlX.js","assets/react-DPIr46qh.js","assets/sliders-horizontal-CGllZrSs.js","assets/storage-DECjFD06.js","assets/store-D5_6Me00.js","assets/supabase-BrCosHje.js","assets/twChips-j7wZvGpQ.js","assets/useDialogFocus-BsxdAlAt.js","assets/workspace-CIvdokPF.css","assets/workspace-DEcTO2Jg.js","assets/worldPerformance-dusvNNWs.js"];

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
