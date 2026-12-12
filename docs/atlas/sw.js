const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-3fc2a09c61f5`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CrWz7Lf2.css","assets/ChartEngine-D9GtlvHS.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPage-tEy1kes4.js","assets/ChartPePane-CAeWmkqt.js","assets/Common-B3NPrzzj.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-Be9TOMRv.js","assets/ConsolePage-DwV-mOgt.css","assets/ConsolePage-SyPLtP_M.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DailyForeignFlow-ztqoLTc6.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-CoTTzjiH.js","assets/EntrySimulator-CNL_4xoB.css","assets/EntrySimulator-DbfUNkwy.js","assets/FinancialsPage-DUcXUe2X.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-ChcV8xvu.js","assets/LiveQuotes-DIk0FVUL.js","assets/MarketCalendar-dKjb19gi.js","assets/MarketClosures-CHc5Px9q.js","assets/MarketTiming-DFSUtzvg.js","assets/MarketsPage-BST3fgTu.css","assets/MarketsPage-DtHFydxa.js","assets/MexcMarketChart-B7NWYlpW.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BhYVmcDa.js","assets/OfficialAlerts-BiUXZrrJ.js","assets/PageFooterNote-CBy0QJvb.js","assets/PeRiverCard-CgIOiaMc.js","assets/PeRiverCard-ujrmxB4L.css","assets/PeRiverChart-BnZAvZK7.js","assets/RatesView-CaYngFij.js","assets/RelativeStrengthPanel-CfIonyaU.js","assets/ReportGate-BTQhpC3P.js","assets/ScreenerPage-B0Sajw0n.css","assets/ScreenerPage-D5Nvfp80.js","assets/SecRadar-7Q75p-19.js","assets/StaticSeriesProvider-Cud1XZzy.js","assets/StockChartList-BUoNgT8j.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-KMF05fO_.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-Cza-wLbW.js","assets/TimeChart-9rTsWvQx.js","assets/TimeChart-BNf67rvU.css","assets/VolumePanel-5kKW4kso.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-CyJoLLmA.js","assets/WorldAssetsView-BHNRWiCl.js","assets/WorldPage-CQ4eD6Tr.js","assets/WorldPage-DYr2PJoi.css","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-Na9DjZ5f.js","assets/breakouts-CHUyKdk3.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BXhDr6jz.js","assets/chart-GTtYNbSF.js","assets/chevron-down-CKW8DfNX.js","assets/dataSources-DpFQjlPN.js","assets/index-COhXAkCc.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-BuEdaKSL.js","assets/indexMaParameters-Zpzy2RPn.js","assets/industryNames-C9L1Q4bg.js","assets/layers-DGBsMdPu.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BUxRddXS.js","assets/listPicker-CY6ftdhn.css","assets/loadFailureReason-BgH0AMim.js","assets/qualityLabels-Cxv1wzwk.js","assets/quoteStatus-BZI8Ojth.js","assets/rates-CSQxt-s6.css","assets/rates-D3GtzabR.js","assets/react-DPIr46qh.js","assets/sliders-horizontal-Ccwm8tfT.js","assets/storage-DECjFD06.js","assets/store-DiIksSzS.js","assets/supabase-BrCosHje.js","assets/twChips-eMEHOv42.js","assets/useDialogFocus-DMXJzYfC.js","assets/workspace-CIvdokPF.css","assets/workspace-CYt-FFmC.js","assets/worldPerformance-CS7qqqSK.js"];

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
