const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-98d4ab0c2818`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-Bb5afiWW.js","assets/ChartEngine-CrWz7Lf2.css","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPage-neyjspb6.js","assets/ChartPePane-BxokNf3z.js","assets/Common-CSGths6y.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-BPymA4E4.js","assets/ConsolePage-CXNrc3PM.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-BeZjSTEs.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DelLLJ2s.js","assets/EntrySimulator-Be5H5an9.js","assets/EntrySimulator-CNL_4xoB.css","assets/FinancialsPage-Dlhclx2-.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-BYZr4dHg.js","assets/LiveQuotes-DFk7aG0x.js","assets/MarketCalendar-DfHzggE0.js","assets/MarketClosures-D5NG2eE_.js","assets/MarketTimeLabels-CaBwAt7N.js","assets/MarketTiming-BJME6_nF.js","assets/MarketsPage-ClA9585j.css","assets/MarketsPage-DkhOWT2a.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-D8Cj_Ju9.js","assets/MiniChart-2lsXGfYJ.js","assets/MiniChart-4yIdjprr.css","assets/OfficialAlerts-CSoGVjNw.js","assets/PageFooterNote-DznETMAU.js","assets/PeRiverCard-BO_5d-Og.js","assets/PeRiverCard-ujrmxB4L.css","assets/PeRiverChart-BTHg_AKv.js","assets/RatesView-BhfV1DCt.js","assets/RelativeStrengthPanel-C6jdvMMM.js","assets/ReportGate-lhUr4KVI.js","assets/ScreenerPage-B0Sajw0n.css","assets/ScreenerPage-BSwS5dgu.js","assets/SecRadar-hepVVXxk.js","assets/StaticSeriesProvider-BActe9ml.js","assets/StockChartList-B2B2SUue.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-6YAfOWoI.js","assets/ThemesPage-Cd6mtznB.js","assets/ThemesPage-MCq5Mse1.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-DHVuwql_.js","assets/VolumePanel-DQD7OuS0.js","assets/WarrantsPage-BJf6RVo0.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-eF0oZFHG.js","assets/WorldPage-DYr2PJoi.css","assets/WorldPage-x5LclmHq.js","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-vSiKQhpf.js","assets/breakouts-C5Uhwjt0.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BXScbSGj.js","assets/chart-CfD6Q502.js","assets/chevron-down-CROl0KYp.js","assets/dataSources-C5swTYLR.js","assets/index-DyjtMj9u.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-K21hzX3d.js","assets/indexMaParameters-rcQkDAog.js","assets/industryNames-C9L1Q4bg.js","assets/layers-DfWVEmX5.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-De0ZchPs.js","assets/loadFailureReason-BuCmzP9S.js","assets/qualityLabels-BebLg80S.js","assets/quoteStatus-BsrijBbf.js","assets/rates-B8kX9zeI.js","assets/rates-CSQxt-s6.css","assets/react-DPIr46qh.js","assets/sliders-horizontal-Dk5rM-_5.js","assets/storage-DECjFD06.js","assets/store-Bs-WpSl6.js","assets/supabase-BrCosHje.js","assets/twChips-BA6AwnAN.js","assets/useDialogFocus-B8KVEXma.js","assets/workspace-CIvdokPF.css","assets/workspace-Ddl727J_.js","assets/worldPerformance-CaI5z2ZK.js"];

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
